"""Visual distribution-grid digital twin topology builder.

Constructs a deterministic, render-ready :class:`DigitalTwinTopologySnapshot`
directly from the live OpenDSS feeder plus the latest Module 1-5 edge state.
The feeder backbone is laid out once per feeder as a deterministic hierarchical
left-to-right orthogonal schematic using NetworkX BFS depth layers and
subtree-leaf-count sibling spacing; transformer/regulator banks, DER, BESS and
consumer-load taps are placed on dedicated orthogonal stubs with strict
minimum spacing.  No feeder ``.dss`` files or runtime state are modified.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import networkx as nx

from gridmind.schemas import (
    BusObservabilityEntry,
    DigitalTwinAssetType,
    DigitalTwinEdge,
    DigitalTwinEdgeType,
    DigitalTwinNode,
    DigitalTwinNodeStatus,
    DigitalTwinSummary,
    DigitalTwinTopologySnapshot,
    EnergyAccountingWaterfall,
    GridConstraintAudit,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    UnifiedPlatformHealthSnapshot,
)
from gridmind.simulation.opendss_engine import (
    FeederConfig,
    OpenDSSEngine,
    PowerFlowSnapshot,
)

# Orthogonal schematic layout constants (in QGraphicsScene pixels).
# Generous bus-column and sibling-tap spacing keeps ETAP labels collision-free.
BUS_LAYER_DX = 420.0
TRANSFORMER_LAYER_DX = BUS_LAYER_DX / 2.0
TAP_STUB_DX = 110.0
SIBLING_DY = 150.0
PARALLEL_TRANSFORMER_DY = 180.0

LayoutKey = tuple[
    str,
    tuple[str, ...],
    tuple[tuple[str, str], ...],
    tuple[tuple[str, str, str], ...],
    tuple[tuple[str, str, str], ...],
]
_LAYOUT_CACHE: dict[LayoutKey, dict[str, tuple[float, float]]] = {}

_STATUS_ORDER: dict[DigitalTwinNodeStatus, int] = {
    "NORMAL": 0,
    "WARNING": 1,
    "CRITICAL": 2,
    "FAULTED": 3,
    "OFFLINE": 3,
}


def _worse_status(
    first: DigitalTwinNodeStatus, second: DigitalTwinNodeStatus
) -> DigitalTwinNodeStatus:
    return first if _STATUS_ORDER[first] >= _STATUS_ORDER[second] else second


def _voltage_status(voltage_pu: float) -> DigitalTwinNodeStatus:
    if voltage_pu <= 0.05:
        return "OFFLINE"
    if voltage_pu < 0.95 or voltage_pu > 1.05:
        return "CRITICAL"
    if voltage_pu < 0.97 or voltage_pu > 1.03:
        return "WARNING"
    return "NORMAL"


def _orthogonal_layout(
    feeder_id: str,
    buses: Sequence[str],
    connections: Sequence[tuple[str, str]],
    attachments: Sequence[tuple[str, str, str]],
    transformer_specs: Sequence[tuple[str, str, str]],
    source_bus: str,
) -> dict[str, tuple[float, float]]:
    """Build a deterministic left-to-right orthogonal schematic layout.

    Bus depth layers come from a NetworkX BFS from the substation.  Sibling
    subtrees receive contiguous leaf slots (Reingold-Tilford style leaf-count
    spacing), transformer banks sit on the mid-layer between parent and child
    buses, and loads/PV/BESS/Wind tap off their host bus on short orthogonal
    stubs.  All coordinates are finite scene pixels cached per feeder graph.
    """
    sorted_buses = tuple(sorted(set(buses)))
    normalized_connections = tuple(
        sorted(
            {
                (min(left, right), max(left, right))
                for left, right in connections
                if left != right and left in sorted_buses and right in sorted_buses
            }
        )
    )
    sorted_attachments = tuple(sorted(attachments))
    sorted_transformers = tuple(sorted(transformer_specs))
    key: LayoutKey = (
        feeder_id,
        sorted_buses,
        normalized_connections,
        sorted_attachments,
        sorted_transformers,
    )
    cached = _LAYOUT_CACHE.get(key)
    if cached is not None:
        return cached

    graph = nx.Graph()
    for bus in sorted_buses:
        graph.add_node(bus)
    for left, right in normalized_connections:
        graph.add_edge(left, right)

    root = source_bus if source_bus in sorted_buses else (
        sorted_buses[0] if sorted_buses else ""
    )
    depth: dict[str, int] = {}
    parent_of: dict[str, str] = {}
    component_offset_x: dict[str, float] = {}
    roots: list[str] = []
    max_primary_depth = 0

    def _bfs_depths(component_root: str) -> dict[str, int]:
        depths: dict[str, int] = {component_root: 0}
        queue: deque[str] = deque([component_root])
        while queue:
            current = queue.popleft()
            for neighbor in sorted(
                str(item) for item in graph.neighbors(current)
            ):
                if neighbor not in depths:
                    depths[neighbor] = depths[current] + 1
                    queue.append(neighbor)
        return depths

    def _explore_tree(component_root: str, offset_x: float) -> None:
        nonlocal max_primary_depth
        if component_root not in graph:
            return
        roots.append(component_root)
        component_depth = _bfs_depths(component_root)
        component_nodes = sorted(
            (node for node in component_depth if node not in depth),
            key=lambda node: (int(component_depth[node]), str(node)),
        )
        for node in component_nodes:
            depth[str(node)] = int(component_depth[node])
            component_offset_x[str(node)] = offset_x
            if node != component_root and node not in parent_of:
                # Deterministic BFS parent: nearest predecessor at depth-1.
                predecessors = sorted(
                    str(neighbor)
                    for neighbor in graph.neighbors(node)
                    if str(neighbor) in depth
                    and depth[str(neighbor)] == depth[str(node)] - 1
                )
                if predecessors:
                    parent_of[str(node)] = predecessors[0]
        max_primary_depth = max(max_primary_depth, max(component_depth.values(), default=0))

    if root:
        _explore_tree(root, 0.0)
    next_component_x = float(max_primary_depth + 2) * BUS_LAYER_DX
    for bus in sorted_buses:
        if bus not in depth:
            _explore_tree(bus, next_component_x)
            next_component_x += float(max_primary_depth + 2) * BUS_LAYER_DX

    children_buses: dict[str, list[str]] = {}
    for child, parent in sorted(parent_of.items()):
        children_buses.setdefault(parent, []).append(child)
    for children in children_buses.values():
        children.sort()

    attachments_by_bus: dict[str, list[tuple[str, str, str]]] = {}
    orphan_attachments: list[tuple[str, str, str]] = []
    for node_id, host_bus, asset_type in sorted_attachments:
        if host_bus in depth:
            attachments_by_bus.setdefault(host_bus, []).append(
                (node_id, host_bus, asset_type)
            )
        else:
            orphan_attachments.append((node_id, host_bus, asset_type))

    positions: dict[str, tuple[float, float]] = {}
    bus_y: dict[str, float] = {}
    tap_spacing = 190.0

    def _own_height(bus: str) -> float:
        count = len(attachments_by_bus.get(bus, []))
        if count <= 1:
            return SIBLING_DY
        return max(SIBLING_DY, float(count - 1) * tap_spacing + tap_spacing)

    subtree_height: dict[str, float] = {}

    def _measure_bus(bus: str) -> float:
        children = children_buses.get(bus, [])
        children_total = sum(_measure_bus(child) for child in children)
        height = max(_own_height(bus), children_total, SIBLING_DY)
        subtree_height[bus] = height
        return height

    def _place_taps(bus: str, x: float, y: float) -> None:
        taps = attachments_by_bus.get(bus, [])
        count = len(taps)
        if count == 0:
            return
        for index, (node_id, _host_bus, _asset_type) in enumerate(taps):
            offset = (float(index) - float(count - 1) / 2.0) * tap_spacing
            positions[node_id] = (
                round(x + TAP_STUB_DX, 4),
                round(y + offset, 4),
            )

    def _place_bus(bus: str, top: float) -> None:
        x = component_offset_x.get(bus, 0.0) + float(depth.get(bus, 0)) * BUS_LAYER_DX
        height = subtree_height[bus]
        children = children_buses.get(bus, [])
        if children:
            children_total = sum(subtree_height[child] for child in children)
            cursor = top + (height - children_total) / 2.0
            for child in children:
                _place_bus(child, cursor)
                cursor += subtree_height[child]
        y = top + height / 2.0
        bus_y[bus] = y
        positions[f"bus:{bus}"] = (round(x, 4), round(y, 4))
        _place_taps(bus, x, y)

    cursor_y = 0.0
    for component_root in roots:
        if f"bus:{component_root}" not in positions:
            height = _measure_bus(component_root)
            _place_bus(component_root, cursor_y)
            cursor_y += height
    # Any orphan bus (defensive fallback) still receives finite unique coords.
    for bus in sorted_buses:
        if f"bus:{bus}" not in positions:
            x = float(depth.get(bus, 0)) * BUS_LAYER_DX
            height = SIBLING_DY
            y = cursor_y + height / 2.0
            cursor_y += height
            bus_y[bus] = y
            positions[f"bus:{bus}"] = (round(x, 4), round(y, 4))
            _place_taps(bus, x, y)
    # Orphan attachments tap off the substation/root column.
    root_y = positions.get(f"bus:{root}", (0.0, 0.0))[1] if root else 0.0
    for index, (node_id, _host_bus, _asset_type) in enumerate(orphan_attachments):
        offset = (float(index) - float(len(orphan_attachments) - 1) / 2.0) * 90.0
        positions[node_id] = (round(TAP_STUB_DX, 4), round(root_y + offset, 4))

    # Place transformer/regulator banks at the mid-layer between parent & child.
    transformer_groups: dict[tuple[str, str], list[str]] = {}
    for short_name, bus1, bus2 in sorted_transformers:
        left = str(bus1).lower()
        right = str(bus2).lower()
        if left == right or left not in depth or right not in depth:
            continue
        if parent_of.get(right) == left:
            parent, child = left, right
        elif parent_of.get(left) == right:
            parent, child = right, left
        elif depth[left] <= depth[right]:
            parent, child = left, right
        else:
            parent, child = right, left
        transformer_groups.setdefault((parent, child), []).append(short_name)
    for (parent, child), names in sorted(transformer_groups.items()):
        parent_xy = positions[f"bus:{parent}"]
        child_xy = positions[f"bus:{child}"]
        # Always centre inline transformers/regulators at the exact midpoint
        # between the upstream and downstream bus columns.
        x = (parent_xy[0] + child_xy[0]) / 2.0
        y_mid = (parent_xy[1] + child_xy[1]) / 2.0
        count = len(names)
        for index, short_name in enumerate(sorted(names)):
            offset = (float(index) - float(count - 1) / 2.0) * PARALLEL_TRANSFORMER_DY
            y = y_mid + offset
            if not math.isfinite(x) or not math.isfinite(y):
                x, y = 0.0, 0.0
            positions[f"transformer:{short_name}"] = (
                round(x, 4),
                round(y, 4),
            )

    if positions:
        min_x = min(point[0] for point in positions.values())
        min_y = min(point[1] for point in positions.values())
        if min_x != 0.0 or min_y != 0.0:
            positions = {
                node_id: (round(point[0] - min_x, 4), round(point[1] - min_y, 4))
                for node_id, point in positions.items()
            }
    _LAYOUT_CACHE[key] = positions
    return positions


def _mean_phases(values: Mapping[int, float], default: float = 1.0) -> float:
    if not values:
        return default
    finite = [float(value) for value in values.values() if math.isfinite(float(value))]
    if not finite:
        return default
    return float(sum(finite) / len(finite))


def _phase_voltage_dict(values: Mapping[int, float]) -> dict[str, object]:
    labels = {1: "A", 2: "B", 3: "C"}
    return {
        labels.get(int(phase), str(phase)): round(float(magnitude), 5)
        for phase, magnitude in sorted(values.items())
    }


def build_digital_twin_topology(
    *,
    engine: OpenDSSEngine,
    feeder_config: FeederConfig,
    snapshot: PowerFlowSnapshot | None = None,
    state_estimate: StateEstimateResult | None = None,
    grid_audit: GridConstraintAudit | None = None,
    transformer_risks: Sequence[TransformerRiskEvent] = (),
    frame: TelemetryFrame | None = None,
    unified_health: UnifiedPlatformHealthSnapshot | None = None,
    ntl_accounting: EnergyAccountingWaterfall | None = None,
    active_fault: Mapping[str, object] | None = None,
    flisr_fault_detected: bool = False,
    flisr_suspected_section: str | None = None,
    suspected_edge_names: Sequence[str] = (),
    step: int = 0,
    timestamp_utc: datetime | None = None,
) -> DigitalTwinTopologySnapshot:
    """Build one deterministic digital twin snapshot from live engine state."""
    topology_edges = engine.get_topology_edges()
    bus_names = {str(bus).lower() for bus in engine.bus_names}
    for edge in topology_edges:
        bus_names.add(str(edge.bus1).lower())
        bus_names.add(str(edge.bus2).lower())
    source_bus = engine.source_bus.lower()
    sorted_buses = sorted(bus_names)

    connection_pairs: list[tuple[str, str]] = []
    transformer_specs: list[tuple[str, str, str]] = []
    for edge in topology_edges:
        left = str(edge.bus1).lower()
        right = str(edge.bus2).lower()
        if left != right:
            connection_pairs.append((left, right))
        if edge.element_type == "transformer":
            short_name = edge.element_name.split(".")[-1].lower()
            transformer_specs.append((short_name, left, right))

    load_kw_by_name = engine.get_load_kw_by_name()
    pv_outputs = dict(frame.pv_outputs_kw) if frame is not None else {}
    wind_outputs = dict(frame.wind_outputs_kw) if frame is not None else {}
    bess_soc = dict(frame.bess_soc_pct) if frame is not None else {}
    bess_power = dict(frame.bess_power_kw) if frame is not None else {}
    attachment_specs: list[tuple[str, str, str]] = []
    for pv in feeder_config.pv_units:
        attachment_specs.append(
            (f"pv:{pv.name.lower()}", str(pv.bus).lower(), "PV_DER")
        )
    for bess in feeder_config.bess_units:
        attachment_specs.append(
            (f"bess:{bess.name.lower()}", str(bess.bus).lower(), "BESS")
        )
    for load_name, (load_bus, _actual_kw) in sorted(load_kw_by_name.items()):
        attachment_specs.append(
            (f"load:{load_name.lower()}", str(load_bus).lower(), "CONSUMER_LOAD")
        )
    for wind_name in sorted(wind_outputs):
        wind_bus = "67" if "67" in bus_names else source_bus
        attachment_specs.append(
            (f"wind:{wind_name.lower()}", wind_bus, "WIND_DER")
        )
    positions = _orthogonal_layout(
        engine.feeder_id,
        sorted_buses,
        connection_pairs,
        attachment_specs,
        transformer_specs,
        source_bus,
    )

    # Estimated / measured bus voltage profiles.
    estimated_phases: dict[str, dict[int, float]] = {}
    if state_estimate is not None:
        for bus_id, phases in state_estimate.estimated_voltages_pu.items():
            estimated_phases[str(bus_id).lower()] = {
                int(phase): float(value) for phase, value in phases.items()
            }
    snapshot_phases: dict[str, dict[int, float]] = {}
    if snapshot is not None:
        for bus_id, phases in snapshot.bus_voltages_pu.items():
            snapshot_phases[str(bus_id).lower()] = {
                int(phase): float(value) for phase, value in phases.items()
            }
    live_phases = estimated_phases or snapshot_phases

    observability_by_bus: dict[str, BusObservabilityEntry] = {}
    if state_estimate is not None and state_estimate.observability_map is not None:
        for entry in state_estimate.observability_map.buses:
            observability_by_bus[entry.bus_id.lower()] = entry
    observed_measured_buses: set[str] = set()
    if frame is not None:
        for bus_id, measurement in frame.bus_measurements.items():
            if measurement.observed and measurement.phase_voltages_pu:
                observed_measured_buses.add(bus_id.lower())

    risk_by_asset: dict[str, TransformerRiskEvent] = {
        risk.asset_id.lower(): risk for risk in transformer_risks
    }
    audit_reverse_branches: set[str] = set()
    if grid_audit is not None:
        for branch in grid_audit.reverse_power_flow_branches:
            audit_reverse_branches.add(branch.branch_name.split(".")[-1].lower())
    suspected_edges = {
        str(name).split(".")[-1].lower() for name in suspected_edge_names if str(name)
    }
    active_fault_bus = (
        str(active_fault.get("bus", "")).strip().lower()
        if active_fault is not None
        else ""
    )
    active_fault_type = (
        str(active_fault.get("fault_type", "NONE"))
        if active_fault is not None
        else "NONE"
    )

    branch_currents: dict[str, list[float]] = {}
    if snapshot is not None:
        for name, currents in snapshot.branch_currents_a.items():
            branch_currents[str(name).lower()] = list(currents)
            branch_currents[str(name).lower().split(".")[-1]] = list(currents)

    transformer_loading: dict[str, float] = {}
    transformer_details: dict[str, dict[str, object]] = {}
    if snapshot is not None:
        for name, metric in snapshot.transformer_metrics.items():
            key = str(name).lower()
            loading = max(0.0, float(metric.load_factor_k) * 100.0)
            transformer_loading[key] = loading
            transformer_details[key] = {
                "rated_kva": round(float(metric.rated_kva), 3),
                "load_kva": round(float(metric.kva_total), 3),
                "load_factor_k": round(float(metric.load_factor_k), 4),
                "phase_unbalance_pct": round(float(metric.phase_unbalance_pct), 3),
                "neg_seq_ratio": round(float(metric.neg_seq_ratio), 5),
                "neutral_current_a": round(float(metric.neutral_current_a), 3),
            }
    for asset_id, risk_event in risk_by_asset.items():
        transformer_loading.setdefault(
            asset_id, max(0.0, float(risk_event.load_factor_k) * 100.0)
        )

    nodes: list[DigitalTwinNode] = []
    edges: list[DigitalTwinEdge] = []
    node_ids: set[str] = set()

    def add_node(node: DigitalTwinNode) -> None:
        if node.node_id in node_ids:
            return
        node_ids.add(node.node_id)
        nodes.append(node)

    # ---- bus / substation nodes ---- #
    for bus in sorted_buses:
        xy = positions.get(f"bus:{bus}", (0.0, 0.0))
        phases = live_phases.get(bus, {})
        voltage = _mean_phases(phases)
        obs_entry = observability_by_bus.get(bus)
        tier: str = "PSEUDO_ESTIMATED"
        sensor_source = "PSEUDO_MEASUREMENT"
        ansi_status = "NORMAL"
        vuf_pct = 0.0
        posterior_sigma = 0.0
        if obs_entry is not None:
            tier = str(obs_entry.observability_tier)
            sensor_source = str(obs_entry.sensor_source)
            ansi_status = str(obs_entry.ansi_status)
            vuf_pct = float(obs_entry.vuf_pct)
            posterior_sigma = float(obs_entry.posterior_sigma_pu)
        elif bus in observed_measured_buses:
            tier = "DIRECT_SENSOR"
            sensor_source = "SUBSTATION_SCADA" if bus == source_bus else "SMART_METER_AMI"
        status = _voltage_status(voltage)
        if active_fault_bus and bus == active_fault_bus:
            status = "FAULTED"
        elif flisr_fault_detected and bus == active_fault_bus:
            status = _worse_status(status, "CRITICAL")
        asset_type: DigitalTwinAssetType = (
            "SUBSTATION" if bus == source_bus else "BUS"
        )
        add_node(
            DigitalTwinNode(
                node_id=f"bus:{bus}",
                asset_type=asset_type,
                label=f"{'Substation' if bus == source_bus else 'Bus'} {bus}",
                x=xy[0],
                y=xy[1],
                voltage_pu=round(voltage, 5),
                loading_pct=0.0,
                status=status,
                observability_tier=(
                    "DIRECT_SENSOR" if tier == "DIRECT_SENSOR" else "PSEUDO_ESTIMATED"
                ),
                inspector_details={
                    "bus_id": bus,
                    "phases": sorted(phases),
                    "phase_voltages_pu": _phase_voltage_dict(phases),
                    "voltage_pu": round(voltage, 5),
                    "observability_tier": tier,
                    "sensor_source": sensor_source,
                    "ansi_status": ansi_status,
                    "vuf_pct": round(vuf_pct, 3),
                    "posterior_sigma_pu": round(posterior_sigma, 6),
                    "is_substation_source": bus == source_bus,
                    "active_fault_type": (
                        active_fault_type if bus == active_fault_bus else "NONE"
                    ),
                },
            )
        )

    # ---- line / switch / transformer edges + transformer nodes ---- #
    for edge in topology_edges:
        short = edge.element_name.split(".")[-1].lower()
        left = str(edge.bus1).lower()
        right = str(edge.bus2).lower()
        is_closed = bool(edge.is_closed)
        if edge.element_type == "transformer":
            loading = transformer_loading.get(short, 0.0)
            transformer_risk = risk_by_asset.get(short)
            asset_id = f"transformer:{short}"
            xy = positions.get(asset_id, (0.0, 0.0))
            transformer_host_voltage = _mean_phases(live_phases.get(right, {}))
            status = _voltage_status(transformer_host_voltage)
            if loading >= 100.0:
                status = _worse_status(status, "CRITICAL")
            elif loading >= 85.0:
                status = _worse_status(status, "WARNING")
            details = dict(transformer_details.get(short, {}))
            details.update(
                {
                    "asset_id": short,
                    "from_bus": left,
                    "to_bus": right,
                    "loading_pct": round(loading, 3),
                    "is_closed": is_closed,
                }
            )
            if transformer_risk is not None:
                details.update(
                    {
                        "top_oil_c": round(float(transformer_risk.top_oil_c), 3),
                        "hot_spot_c": round(float(transformer_risk.hot_spot_c), 3),
                        "health_index": round(float(transformer_risk.health_index), 3),
                        "health_band": str(transformer_risk.health_band),
                        "fault_mode": str(transformer_risk.fault_mode),
                        "risk_level": str(transformer_risk.risk_level),
                        "recommended_headroom_kva": round(
                            float(transformer_risk.recommended_headroom_kva), 3
                        ),
                        "estimated_minutes_to_120c": transformer_risk.estimated_minutes_to_120c,
                        "sensor_trust_guarded": bool(
                            transformer_risk.sensor_trust_guarded
                        ),
                    }
                )
                if transformer_risk.risk_level.value in ("HIGH", "CRITICAL"):
                    status = _worse_status(
                        status,
                        "CRITICAL"
                        if transformer_risk.risk_level.value == "CRITICAL"
                        else "WARNING",
                    )
                if str(transformer_risk.fault_mode) != "NORMAL":
                    status = _worse_status(status, "WARNING")
            if active_fault_bus and active_fault_bus in (left, right):
                status = _worse_status(status, "FAULTED")
            transformer_obs = observability_by_bus.get(right)
            node_tier: str = "PSEUDO_ESTIMATED"
            if (
                transformer_obs is not None
                and str(transformer_obs.observability_tier) == "DIRECT_SENSOR"
            ):
                node_tier = "DIRECT_SENSOR"
            add_node(
                DigitalTwinNode(
                    node_id=asset_id,
                    asset_type="TRANSFORMER",
                    label=str(edge.element_name),
                    x=xy[0],
                    y=xy[1],
                    voltage_pu=round(transformer_host_voltage, 5),
                    loading_pct=round(loading, 3),
                    status=status,
                    observability_tier=(
                        "DIRECT_SENSOR"
                        if node_tier == "DIRECT_SENSOR"
                        else "PSEUDO_ESTIMATED"
                    ),
                    inspector_details=details,
                )
            )
            for direction, from_node, to_node in (
                ("in", f"bus:{left}", asset_id),
                ("out", asset_id, f"bus:{right}"),
            ):
                edges.append(
                    DigitalTwinEdge(
                        edge_id=f"edge:transformer:{short}:{direction}",
                        from_node=from_node,
                        to_node=to_node,
                        edge_type="TRANSFORMER_LINK",
                        is_closed=is_closed,
                        loading_pct=round(loading, 3),
                        reverse_power_flow=False,
                        is_faulted_segment=bool(
                            active_fault_bus and active_fault_bus in (left, right)
                        ),
                        label=str(edge.element_name),
                    )
                )
            continue

        edge_type: DigitalTwinEdgeType
        if edge.normally_open:
            edge_type = "TIE_SWITCH"
        elif edge.is_switch:
            edge_type = "SECTIONALIZING_SWITCH"
        else:
            edge_type = "FEEDER_LINE"
        currents = branch_currents.get(short, [])
        norm_amps = float(edge.norm_amps)
        if currents and norm_amps > 0.0:
            loading = max(0.0, max(float(value) for value in currents) / norm_amps * 100.0)
        else:
            loading = 0.0
        edges.append(
            DigitalTwinEdge(
                edge_id=f"edge:line:{short}",
                from_node=f"bus:{left}",
                to_node=f"bus:{right}",
                edge_type=edge_type,
                is_closed=is_closed,
                loading_pct=round(loading, 3),
                reverse_power_flow=short in audit_reverse_branches,
                is_faulted_segment=bool(
                    short in suspected_edges
                    or (active_fault_bus and active_fault_bus in (left, right))
                ),
                label=str(edge.element_name),
            )
        )

    # ---- host-bus voltages helper for attachments ---- #
    def host_voltage(bus_id: str) -> float:
        return _mean_phases(live_phases.get(bus_id.lower(), {}))

    def host_status(bus_id: str) -> DigitalTwinNodeStatus:
        key = bus_id.lower()
        status = _voltage_status(host_voltage(key))
        if active_fault_bus and key == active_fault_bus:
            return "FAULTED"
        return status

    def host_tier(bus_id: str) -> str:
        key = bus_id.lower()
        entry = observability_by_bus.get(key)
        if entry is not None:
            return str(entry.observability_tier)
        return "DIRECT_SENSOR" if key in observed_measured_buses else "PSEUDO_ESTIMATED"

    # ---- PV DER nodes ---- #
    for pv in feeder_config.pv_units:
        node_id = f"pv:{pv.name.lower()}"
        bus = str(pv.bus).lower()
        xy = positions.get(node_id, (0.0, 0.0))
        output_kw = max(0.0, float(pv_outputs.get(pv.name, 0.0)))
        loading = min(500.0, output_kw / max(float(pv.rated_kw), 1e-9) * 100.0)
        add_node(
            DigitalTwinNode(
                node_id=node_id,
                asset_type="PV_DER",
                label=f"PV {pv.name}",
                x=xy[0],
                y=xy[1],
                voltage_pu=round(host_voltage(bus), 5),
                loading_pct=round(loading, 3),
                status=host_status(bus),
                observability_tier=(
                    "DIRECT_SENSOR"
                    if host_tier(bus) == "DIRECT_SENSOR"
                    else "PSEUDO_ESTIMATED"
                ),
                inspector_details={
                    "name": pv.name,
                    "bus_id": bus,
                    "rated_kw": round(float(pv.rated_kw), 3),
                    "output_kw": round(output_kw, 3),
                    "capacity_factor_pct": round(loading, 3),
                    "asset_type": "PV_DER",
                },
            )
        )

    # ---- runtime wind DER nodes (when wind mode is enabled) ---- #
    for wind_name, wind_kw in sorted(wind_outputs.items()):
        node_id = f"wind:{wind_name.lower()}"
        bus = "67" if "67" in bus_names else source_bus
        xy = positions.get(node_id, (0.0, 0.0))
        output_kw = max(0.0, float(wind_kw))
        add_node(
            DigitalTwinNode(
                node_id=node_id,
                asset_type="WIND_DER",
                label=f"Wind {wind_name}",
                x=xy[0],
                y=xy[1],
                voltage_pu=round(host_voltage(bus), 5),
                loading_pct=round(min(500.0, output_kw / 200.0 * 100.0), 3),
                status=host_status(bus),
                observability_tier="PSEUDO_ESTIMATED",
                inspector_details={
                    "name": wind_name,
                    "bus_id": bus,
                    "output_kw": round(output_kw, 3),
                    "asset_type": "WIND_DER",
                    "runtime_generator": True,
                },
            )
        )

    # ---- BESS nodes ---- #
    for bess in feeder_config.bess_units:
        node_id = f"bess:{bess.name.lower()}"
        bus = str(bess.bus).lower()
        xy = positions.get(node_id, (0.0, 0.0))
        soc = float(bess_soc.get(bess.name, 50.0))
        power_kw = float(bess_power.get(bess.name, 0.0))
        if power_kw > 0.05:
            mode = "DISCHARGING"
        elif power_kw < -0.05:
            mode = "CHARGING"
        else:
            mode = "IDLE"
        status = host_status(bus)
        if soc <= 15.0:
            status = _worse_status(status, "WARNING")
        add_node(
            DigitalTwinNode(
                node_id=node_id,
                asset_type="BESS",
                label=f"BESS {bess.name}",
                x=xy[0],
                y=xy[1],
                voltage_pu=round(host_voltage(bus), 5),
                loading_pct=round(
                    min(500.0, abs(power_kw) / max(float(bess.max_kw), 1e-9) * 100.0), 3
                ),
                status=status,
                observability_tier=(
                    "DIRECT_SENSOR"
                    if host_tier(bus) == "DIRECT_SENSOR"
                    else "PSEUDO_ESTIMATED"
                ),
                inspector_details={
                    "name": bess.name,
                    "bus_id": bus,
                    "soc_pct": round(soc, 3),
                    "power_kw": round(power_kw, 3),
                    "max_kw": round(float(bess.max_kw), 3),
                    "energy_kwh": round(float(bess.energy_kwh), 3),
                    "mode": mode,
                    "asset_type": "BESS",
                },
            )
        )

    # ---- consumer load nodes ---- #
    smart_meters = dict(frame.smart_meters) if frame is not None else {}
    for load_name, (bus, actual_kw) in sorted(load_kw_by_name.items()):
        node_id = f"load:{load_name.lower()}"
        bus_key = str(bus).lower()
        xy = positions.get(node_id, (0.0, 0.0))
        meter = smart_meters.get(load_name)
        interval_kwh = float(meter.interval_kwh) if meter is not None else None
        status = host_status(bus_key)
        add_node(
            DigitalTwinNode(
                node_id=node_id,
                asset_type="CONSUMER_LOAD",
                label=f"Load {load_name}",
                x=xy[0],
                y=xy[1],
                voltage_pu=round(host_voltage(bus_key), 5),
                loading_pct=0.0,
                status=status,
                observability_tier=(
                    "DIRECT_SENSOR"
                    if meter is not None and meter.observed
                    else "PSEUDO_ESTIMATED"
                ),
                inspector_details={
                    "load_name": load_name,
                    "meter_id": meter.meter_id if meter is not None else load_name,
                    "bus_id": bus_key,
                    "actual_kw": round(float(actual_kw), 3),
                    "interval_kwh": (
                        round(interval_kwh, 3) if interval_kwh is not None else None
                    ),
                    "measured": meter is not None and meter.observed,
                    "asset_type": "CONSUMER_LOAD",
                },
            )
        )

    # Lift bus loading_pct from the highest incident branch/transformer loading.
    incident_loading: dict[str, float] = {}
    for twin_edge in edges:
        if twin_edge.loading_pct <= 0.0:
            continue
        for node_id in (twin_edge.from_node, twin_edge.to_node):
            if node_id.startswith("bus:"):
                incident_loading[node_id] = max(
                    incident_loading.get(node_id, 0.0),
                    float(twin_edge.loading_pct),
                )
    updated_nodes: list[DigitalTwinNode] = []
    for node in nodes:
        if node.node_id in incident_loading and node.loading_pct == 0.0:
            updated_nodes.append(
                node.model_copy(
                    update={"loading_pct": round(incident_loading[node.node_id], 3)}
                )
            )
        else:
            updated_nodes.append(node)
    nodes = updated_nodes

    # ---- summary counters ---- #
    transformer_nodes = [node for node in nodes if node.asset_type == "TRANSFORMER"]
    max_loading = max((float(node.loading_pct) for node in nodes), default=0.0)
    max_loading = max(
        max_loading, max((float(edge.loading_pct) for edge in edges), default=0.0)
    )
    active_anomalies = sum(
        1 for node in nodes if node.status in ("WARNING", "CRITICAL", "FAULTED", "OFFLINE")
    )
    if (
        active_anomalies == 0
        and state_estimate is not None
        and state_estimate.anomaly_classification is not None
        and state_estimate.anomaly_classification.mode != "NORMAL_STATE"
    ):
        active_anomalies = 1
    renewable_kw = 0.0
    if frame is not None:
        renewable_kw = float(sum(frame.pv_outputs_kw.values())) + float(
            sum(frame.wind_outputs_kw.values())
        )
    if bess_soc:
        mean_soc = float(sum(float(value) for value in bess_soc.values()) / len(bess_soc))
    else:
        mean_soc = 50.0
    active_faults = 1 if (active_fault is not None or flisr_fault_detected) else 0
    technical_loss_pct = 0.0
    if snapshot is not None:
        supplied = max(0.0, float(snapshot.substation_p_kw)) + max(
            0.0, float(snapshot.total_losses_kw)
        )
        if supplied > 1e-9:
            technical_loss_pct = min(100.0, float(snapshot.total_losses_kw) / supplied * 100.0)
    atc_loss_pct = (
        float(ntl_accounting.atc_loss_pct)
        if ntl_accounting is not None and float(ntl_accounting.atc_loss_pct) > 0.0
        else 0.0
    )
    suspected_ntl_pct = (
        float(ntl_accounting.suspected_ntl_pct) if ntl_accounting is not None else 0.0
    )
    estimated_loss_pct = atc_loss_pct if atc_loss_pct > 0.0 else technical_loss_pct
    health_score = (
        float(unified_health.platform_health_score)
        if unified_health is not None
        else 100.0
    )
    summary = DigitalTwinSummary(
        monitored_transformers=len(transformer_nodes),
        active_anomalies=active_anomalies,
        current_network_loading_pct=round(max_loading, 3),
        renewable_generation_kw=round(renewable_kw, 3),
        bess_soc_pct=round(max(0.0, min(100.0, mean_soc)), 3),
        active_faults=active_faults,
        estimated_loss_pct=round(max(0.0, min(100.0, estimated_loss_pct)), 4),
        atc_loss_pct=round(max(0.0, min(100.0, atc_loss_pct)), 4),
        suspected_ntl_pct=round(max(0.0, min(100.0, suspected_ntl_pct)), 4),
        platform_health_score=round(max(0.0, min(100.0, health_score)), 3),
    )
    resolved_timestamp = (
        timestamp_utc
        if timestamp_utc is not None
        else (
            unified_health.timestamp
            if unified_health is not None
            else (
                frame.timestamp_utc
                if frame is not None
                else datetime.now(UTC)
            )
        )
    )
    return DigitalTwinTopologySnapshot(
        feeder_id=engine.feeder_id,
        step=step,
        timestamp_utc=resolved_timestamp,
        nodes=nodes,
        edges=edges,
        summary=summary,
        monitored_transformers=summary.monitored_transformers,
        active_anomalies=summary.active_anomalies,
        current_network_loading_pct=summary.current_network_loading_pct,
        renewable_generation_kw=summary.renewable_generation_kw,
        bess_soc_pct=summary.bess_soc_pct,
        active_faults=summary.active_faults,
        estimated_loss_pct=summary.estimated_loss_pct,
        atc_loss_pct=summary.atc_loss_pct,
        suspected_ntl_pct=summary.suspected_ntl_pct,
        platform_health_score=summary.platform_health_score,
    )
