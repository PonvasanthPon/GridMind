"""Module 2A - NetworkX feeder topology graph and sectionalizing zone locator.

The feeder is modelled as an undirected NetworkX graph whose edges carry
``element_name``, ``is_switch``, ``is_closed`` and ``is_tie`` tags.  Removing
every switch edge partitions the feeder into **switch-bounded zones** (the
connected components of the non-switch subgraph); from the closed switches a
zone tree rooted at the substation is derived.  A fault is located to the zone
containing the deepest-sag bus, then isolated by its upstream boundary switch
and the downstream boundary switches that lead to healthy downstream zones.
"""

import re
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

import networkx as nx

from gridmind.modules.fault_flisr.detector import FaultDetectionResult
from gridmind.schemas import FaultLocationCandidate, GridMindModel
from gridmind.simulation.opendss_engine import OpenDSSEngine


def _natural_key(bus: str) -> tuple[tuple[int, int | str], ...]:
    """Sort key ordering ``"2" < "13" < "149"`` instead of lexicographic order."""
    parts: list[tuple[int, int | str]] = []
    for token in re.split(r"(\d+)", bus):
        if not token:
            continue
        parts.append((0, int(token)) if token.isdigit() else (1, token))
    return tuple(parts)


@dataclass(frozen=True)
class ZoneInfo:
    """One switch-bounded zone of the feeder."""

    zone_id: str
    buses: tuple[str, ...]
    total_load_kw: float
    boundary_switches: tuple[str, ...]


@dataclass(frozen=True)
class ZoneTree:
    """Zone adjacency induced by the currently closed switches, rooted at source."""

    parent_switch: dict[str, str | None]
    children: dict[str, list[tuple[str, str]]]
    reachable: set[str] = field(default_factory=set)


class FeederTopologyGraph:
    """Bus-level NetworkX graph plus switch-bounded zone decomposition."""

    def __init__(self, engine: OpenDSSEngine) -> None:
        graph: nx.Graph = nx.Graph()
        edges = engine.get_topology_edges()
        for edge in edges:
            bus1, bus2 = edge.bus1.lower(), edge.bus2.lower()
            if not edge.is_switch:
                if not graph.has_edge(bus1, bus2):
                    graph.add_edge(
                        bus1,
                        bus2,
                        element_name=edge.element_name,
                        is_switch=False,
                        is_closed=True,
                        is_tie=False,
                    )
                continue
            if graph.has_edge(bus1, bus2):
                raise ValueError(
                    f"switch '{edge.element_name}' is parallel to another branch "
                    f"between buses '{bus1}' and '{bus2}'"
                )
            graph.add_edge(
                bus1,
                bus2,
                element_name=edge.element_name,
                is_switch=True,
                is_closed=edge.is_closed,
                is_tie=edge.normally_open,
            )

        self._graph: nx.Graph = graph
        self._source_bus = engine.source_bus.lower()
        self._tie_names = frozenset(
            str(data["element_name"])
            for _u, _v, data in graph.edges(data=True)
            if data["is_switch"] and data["is_tie"]
        )

        loads = engine.get_load_kw_by_name()
        bus_load: dict[str, float] = {}
        for _load_name, (bus, kw) in loads.items():
            key = bus.lower()
            bus_load[key] = bus_load.get(key, 0.0) + float(kw)
        self._bus_load_kw = bus_load

        non_switch: nx.Graph = nx.Graph()
        for node in graph.nodes:
            non_switch.add_node(node)
        for bus1, bus2, data in graph.edges(data=True):
            if not data["is_switch"]:
                non_switch.add_edge(bus1, bus2)

        components = [
            sorted(component, key=_natural_key)
            for component in nx.connected_components(non_switch)
        ]
        components.sort(key=lambda buses: _natural_key(buses[0]))

        self._zones: dict[str, ZoneInfo] = {}
        self._bus_zone: dict[str, str] = {}
        for index, buses in enumerate(components):
            zone_id = f"zone-{index:02d}"
            members = set(buses)
            boundary = sorted(
                {
                    str(data["element_name"])
                    for bus1, bus2, data in graph.edges(data=True)
                    if data["is_switch"] and (bus1 in members or bus2 in members)
                }
            )
            info = ZoneInfo(
                zone_id=zone_id,
                buses=tuple(buses),
                total_load_kw=float(sum(bus_load.get(bus, 0.0) for bus in buses)),
                boundary_switches=tuple(boundary),
            )
            self._zones[zone_id] = info
            for bus in buses:
                self._bus_zone[bus] = zone_id
        self._zone_order = [f"zone-{index:02d}" for index in range(len(components))]

    # ------------------------------ properties ----------------------------- #
    @property
    def graph(self) -> nx.Graph:
        return self._graph

    @property
    def source_bus(self) -> str:
        return self._source_bus

    @property
    def source_zone_id(self) -> str:
        return self._bus_zone[self._source_bus]

    @property
    def zones(self) -> tuple[ZoneInfo, ...]:
        return tuple(self._zones[zone_id] for zone_id in self._zone_order)

    @property
    def tie_switch_names(self) -> frozenset[str]:
        return self._tie_names

    def zone(self, zone_id: str) -> ZoneInfo:
        return self._zones[zone_id]

    def zone_of(self, bus: str) -> str:
        key = bus.lower()
        if key not in self._bus_zone:
            raise KeyError(f"bus '{bus}' is not part of the feeder topology graph")
        return self._bus_zone[key]

    def load_kw(self, bus: str) -> float:
        return self._bus_load_kw.get(bus.lower(), 0.0)

    def switch_edges(self) -> Iterator[tuple[str, str, str, bool, bool]]:
        """Yield ``(bus1, bus2, element_name, is_tie, is_closed)`` for each switch."""
        for bus1, bus2, data in self._graph.edges(data=True):
            if data["is_switch"]:
                yield (
                    str(bus1),
                    str(bus2),
                    str(data["element_name"]),
                    bool(data["is_tie"]),
                    bool(data["is_closed"]),
                )

    # ------------------------------- topology ------------------------------ #
    def closed_graph(self, switch_states: Mapping[str, bool]) -> nx.Graph:
        """Return the bus graph containing only currently closed branches."""
        closed: nx.Graph = nx.Graph()
        for bus1, bus2, data in self._graph.edges(data=True):
            if not data["is_switch"]:
                closed.add_edge(bus1, bus2)
                continue
            name = str(data["element_name"])
            if switch_states.get(name, bool(data["is_closed"])):
                closed.add_edge(bus1, bus2)
        return closed

    def build_zone_tree(self, switch_states: Mapping[str, bool]) -> ZoneTree:
        """Root the closed-switch zone adjacency at the substation zone."""
        adjacency: dict[str, list[tuple[str, str]]] = {zone_id: [] for zone_id in self._zones}
        for bus1, bus2, name, _is_tie, default_closed in self.switch_edges():
            if not switch_states.get(name, default_closed):
                continue
            zone1, zone2 = self._bus_zone[bus1], self._bus_zone[bus2]
            if zone1 == zone2:
                continue
            adjacency[zone1].append((zone2, name))
            adjacency[zone2].append((zone1, name))

        parent_switch: dict[str, str | None] = {self.source_zone_id: None}
        children: dict[str, list[tuple[str, str]]] = {zone_id: [] for zone_id in self._zones}
        queue: deque[str] = deque([self.source_zone_id])
        while queue:
            zone = queue.popleft()
            ordered = sorted(adjacency[zone], key=lambda item: (item[1], item[0]))
            for neighbor, switch_name in ordered:
                if neighbor in parent_switch:
                    continue
                parent_switch[neighbor] = switch_name
                children[zone].append((neighbor, switch_name))
                queue.append(neighbor)

        return ZoneTree(
            parent_switch=parent_switch,
            children=children,
            reachable=set(parent_switch),
        )

    def descendants(self, tree: ZoneTree, zone_id: str) -> list[str]:
        """All zones strictly below ``zone_id`` in the rooted zone tree (BFS order)."""
        result: list[str] = []
        queue: deque[str] = deque([zone_id])
        while queue:
            zone = queue.popleft()
            for child, _switch in tree.children.get(zone, []):
                result.append(child)
                queue.append(child)
        return result


class FaultZoneIsolation(GridMindModel):
    """Switch-bounded fault zone and the isolation actions it requires."""

    faulted_zone_id: str
    fault_bus: str
    upstream_switch: str | None
    downstream_switches: list[str]
    isolated_fault_buses: list[str]
    downstream_healthy_zones: list[str]
    downstream_healthy_buses: list[str]
    unserved_kw: float


class FaultZoneLocator:
    """Map a detected fault to its switch-bounded zone and isolation switches."""

    def __init__(self, graph: FeederTopologyGraph) -> None:
        self._graph = graph

    @property
    def graph(self) -> FeederTopologyGraph:
        return self._graph

    def _zone_from_current_surge(
        self, detection: FaultDetectionResult, switch_states: Mapping[str, bool]
    ) -> tuple[str, str] | None:
        """Locate the faulted zone from the deepest branch carrying fault current.

        A low-impedance fault collapses the faulted phase voltage almost
        uniformly, so voltage magnitude alone cannot separate the faulted zone
        from its neighbours.  The surged branches trace the source-to-fault path
        instead: the surged branch whose downstream endpoint is farthest from
        the source bounds the faulted zone.
        """
        if not detection.surged_branches:
            return None
        closed = self._graph.closed_graph(switch_states)
        source = self._graph.source_bus
        if source not in closed:
            return None

        depth: dict[str, int] = {source: 0}
        queue: deque[str] = deque([source])
        while queue:
            node = queue.popleft()
            for neighbor in closed.neighbors(node):
                key = str(neighbor)
                if key not in depth:
                    depth[key] = depth[node] + 1
                    queue.append(key)

        edges_by_name: dict[str, tuple[str, str]] = {}
        for bus1, bus2, data in self._graph.graph.edges(data=True):
            edges_by_name[str(data["element_name"]).lower()] = (str(bus1), str(bus2))

        best: tuple[int, float, str] | None = None
        for branch in sorted(detection.surged_branches):
            ratio = detection.surged_branches[branch]
            lookup = branch.lower() if "." in branch else f"line.{branch.lower()}"
            endpoints = edges_by_name.get(lookup)
            if endpoints is None:
                continue
            bus1, bus2 = endpoints
            if not closed.has_edge(bus1, bus2):
                continue  # open switch or open tie: no fault current can flow
            if bus1 not in depth or bus2 not in depth or depth[bus1] == depth[bus2]:
                continue
            downstream = bus1 if depth[bus1] > depth[bus2] else bus2
            rank = (depth[downstream], ratio)
            if best is None or rank > (best[0], best[1]):
                best = (rank[0], rank[1], downstream)
        if best is None:
            return None
        downstream_bus = best[2]
        return downstream_bus, self._graph.zone_of(downstream_bus)

    def rank_fault_location_candidates(
        self,
        detection: FaultDetectionResult,
        isolation: FaultZoneIsolation,
        *,
        switch_states: Mapping[str, bool],
        top_k: int = 3,
    ) -> tuple[FaultLocationCandidate, ...]:
        """Rank probable faulted line spans inside the isolated zone.

        Evidence combines the measured branch-current surge ratio, adjacency to
        the deepest surged/sagged bus, and graph distance to that fault bus.
        Confidences are normalized across the returned top candidates and sum
        to at most 1.0.
        """
        del switch_states
        zone = self._graph.zone(isolation.faulted_zone_id)
        zone_buses = set(zone.buses)
        fault_bus = isolation.fault_bus.lower()
        subgraph = self._graph.graph.subgraph(zone_buses)
        distances: dict[str, int] = {}
        if fault_bus in subgraph:
            distances[fault_bus] = 0
            queue: deque[str] = deque([fault_bus])
            while queue:
                node = queue.popleft()
                for neighbor in subgraph.neighbors(node):
                    key = str(neighbor)
                    if key not in distances:
                        distances[key] = distances[node] + 1
                        queue.append(key)
        surged = {
            str(key).lower(): float(value)
            for key, value in detection.surged_branches.items()
        }
        sagged = {str(bus).lower() for bus in detection.candidate_fault_buses}
        ranked: list[tuple[float, str, str, str, float, int, bool]] = []
        for bus1, bus2, data in self._graph.graph.edges(data=True):
            if bool(data["is_switch"]):
                continue
            element_name = str(data["element_name"])
            if not element_name.lower().startswith("line."):
                continue
            key1, key2 = str(bus1).lower(), str(bus2).lower()
            if key1 not in zone_buses or key2 not in zone_buses:
                continue
            short_name = element_name.lower().split(".", 1)[-1]
            surge_ratio = surged.get(short_name, 0.0)
            dist1 = distances.get(key1, 999)
            dist2 = distances.get(key2, 999)
            distance = min(dist1, dist2)
            incident = fault_bus in (key1, key2)
            has_sag_evidence = key1 in sagged or key2 in sagged
            raw_score = (
                0.55 * surge_ratio
                + (2.5 if incident else 0.0)
                + (1.0 if has_sag_evidence else 0.0)
                + 1.0 / (1.0 + min(distance, 999))
            )
            ranked.append((raw_score, element_name, key1, key2, surge_ratio, distance, incident))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        top = ranked[: max(1, top_k)]
        if not top:
            return ()
        total_raw = sum(item[0] for item in top)
        if total_raw <= 0.0:
            return ()
        confidences = [item[0] / total_raw for item in top]
        # Guarantee the normalized confidence sum is <= 1.0 despite float rounding.
        running = sum(confidences[:-1])
        if confidences:
            confidences[-1] = max(0.0, min(confidences[-1], 1.0 - running))
        candidates: list[FaultLocationCandidate] = []
        for index, (
            _score,
            element_name,
            bus1,
            bus2,
            surge_ratio,
            distance,
            incident,
        ) in enumerate(top):
            if incident and surge_ratio > 0.0:
                evidence = (
                    f"Deepest surged branch endpoint in {isolation.faulted_zone_id} "
                    f"(surge {surge_ratio:.1f}x)"
                )
            elif incident:
                evidence = (
                    f"Incident to deepest-sag fault bus {fault_bus} "
                    f"in {isolation.faulted_zone_id}"
                )
            else:
                evidence = (
                    f"Graph distance {distance} from fault bus {fault_bus} "
                    f"in {isolation.faulted_zone_id} (surge {surge_ratio:.1f}x)"
                )
            candidates.append(
                FaultLocationCandidate(
                    line_name=element_name,
                    from_bus=bus1,
                    to_bus=bus2,
                    zone_id=isolation.faulted_zone_id,
                    confidence=float(min(1.0, max(0.0, confidences[index]))),
                    surge_ratio=float(surge_ratio),
                    evidence=evidence,
                )
            )
        return tuple(candidates)

    def locate(
        self,
        detection: FaultDetectionResult,
        *,
        switch_states: Mapping[str, bool],
    ) -> FaultZoneIsolation:
        """Identify the faulted zone, the upstream switch and downstream switches."""
        if not detection.fault_detected or not detection.candidate_fault_buses:
            raise ValueError("cannot localise a fault when fault_detected is False")
        located = self._zone_from_current_surge(detection, switch_states)
        if located is None:
            fault_bus = detection.candidate_fault_buses[0].lower()
            faulted_zone = self._graph.zone_of(fault_bus)
        else:
            fault_bus, faulted_zone = located
        tree = self._graph.build_zone_tree(switch_states)
        if faulted_zone not in tree.reachable:
            raise ValueError(
                f"faulted zone '{faulted_zone}' is not energised from the substation source"
            )

        upstream = tree.parent_switch.get(faulted_zone)
        downstream_switches = sorted(
            switch_name
            for _child, switch_name in tree.children.get(faulted_zone, [])
            if switch_name not in self._graph.tie_switch_names
        )

        downstream_zones = self._graph.descendants(tree, faulted_zone)
        downstream_healthy_buses = sorted(
            (bus for zone_id in downstream_zones for bus in self._graph.zone(zone_id).buses),
            key=_natural_key,
        )
        unserved_kw = self._graph.zone(faulted_zone).total_load_kw + sum(
            self._graph.zone(zone_id).total_load_kw for zone_id in downstream_zones
        )

        return FaultZoneIsolation(
            faulted_zone_id=faulted_zone,
            fault_bus=fault_bus,
            upstream_switch=upstream,
            downstream_switches=downstream_switches,
            isolated_fault_buses=list(self._graph.zone(faulted_zone).buses),
            downstream_healthy_zones=downstream_zones,
            downstream_healthy_buses=downstream_healthy_buses,
            unserved_kw=float(unserved_kw),
        )
