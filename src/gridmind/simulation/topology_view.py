"""Visual distribution-grid digital twin topology builder.

Constructs a deterministic, render-ready :class:`DigitalTwinTopologySnapshot`
directly from the live OpenDSS feeder plus the latest Module 1-5 edge state.
The backbone (substation + buses) is laid out once per feeder with NetworkX
Kamada-Kawai and cached; DER, BESS, transformer and consumer-load nodes are
placed deterministically around their host bus.  No feeder ``.dss`` files or
runtime state are modified.
"""

from __future__ import annotations

import hashlib
import math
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

_LAYOUT_CACHE: dict[
    tuple[str, tuple[str, ...], tuple[tuple[str, str], ...]],
    dict[str, tuple[float, float]],
] = {}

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


def _backbone_layout(
    feeder_id: str,
    buses: Sequence[str],
    connections: Sequence[tuple[str, str]],
) -> dict[str, tuple[float, float]]:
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
    key = (feeder_id, sorted_buses, normalized_connections)
    cached = _LAYOUT_CACHE.get(key)
    if cached is not None:
        return cached
    graph = nx.Graph()
    for bus in sorted_buses:
        graph.add_node(bus)
    for left, right in normalized_connections:
        graph.add_edge(left, right)
    positions: dict[str, tuple[float, float]]
    try:
        raw = nx.kamada_kawai_layout(graph)
        positions = {
            str(node): (float(point[0]), float(point[1]))
            for node, point in raw.items()
        }
    except Exception:
        raw_spring = nx.spring_layout(graph, seed=42, iterations=60)
        positions = {
            str(node): (float(point[0]), float(point[1]))
            for node, point in raw_spring.items()
        }
    for bus in sorted_buses:
        x, y = positions.get(bus, (0.0, 0.0))
        if not (math.isfinite(x) and math.isfinite(y)):
            x, y = 0.0, 0.0
        positions[bus] = (x, y)
    if len(positions) > 1:
        xs = [point[0] for point in positions.values()]
        ys = [point[1] for point in positions.values()]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        scale = max(span_x, span_y, 1e-9)
        normalized: dict[str, tuple[float, float]] = {}
        for bus, (x, y) in positions.items():
            nx_pos = 50.0 + (x - (max(xs) + min(xs)) / 2.0) / scale * 80.0
            ny_pos = 35.0 + (y - (max(ys) + min(ys)) / 2.0) / scale * 55.0
            normalized[bus] = (round(nx_pos, 4), round(ny_pos, 4))
        positions = normalized
    elif positions:
        only = next(iter(positions))
        positions[only] = (50.0, 35.0)
    _LAYOUT_CACHE[key] = positions
    return positions


def _offset_position(
    host_xy: tuple[float, float], node_id: str, index: int = 0
) -> tuple[float, float]:
    digest = hashlib.sha256(node_id.encode("utf-8")).digest()
    angle = 2.0 * math.pi * (int.from_bytes(digest[:4], "big") / 2**32)
    ring = 4.5 + float(index % 3) * 1.7
    x = host_xy[0] + ring * math.cos(angle)
    y = host_xy[1] + ring * math.sin(angle)
    return (round(x, 4), round(y, 4))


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
    for edge in topology_edges:
        left = str(edge.bus1).lower()
        right = str(edge.bus2).lower()
        if left != right:
            connection_pairs.append((left, right))
    backbone_positions = _backbone_layout(
        engine.feeder_id, sorted_buses, connection_pairs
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
        xy = backbone_positions.get(bus, (50.0, 35.0))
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
    attachment_index: dict[str, int] = {}

    def next_offset(host_bus: str, node_id: str) -> tuple[float, float]:
        index = attachment_index.get(host_bus, 0)
        attachment_index[host_bus] = index + 1
        return _offset_position(
            backbone_positions.get(host_bus, (50.0, 35.0)), node_id, index
        )

    for edge in topology_edges:
        short = edge.element_name.split(".")[-1].lower()
        left = str(edge.bus1).lower()
        right = str(edge.bus2).lower()
        is_closed = bool(edge.is_closed)
        if edge.element_type == "transformer":
            loading = transformer_loading.get(short, 0.0)
            transformer_risk = risk_by_asset.get(short)
            asset_id = f"transformer:{short}"
            xy = next_offset(right, asset_id)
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
    pv_outputs = dict(frame.pv_outputs_kw) if frame is not None else {}
    for pv in feeder_config.pv_units:
        node_id = f"pv:{pv.name.lower()}"
        bus = str(pv.bus).lower()
        xy = next_offset(bus, node_id)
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
    wind_outputs = dict(frame.wind_outputs_kw) if frame is not None else {}
    for wind_name, wind_kw in sorted(wind_outputs.items()):
        node_id = f"wind:{wind_name.lower()}"
        bus = "67" if "67" in bus_names else source_bus
        xy = next_offset(bus, node_id)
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
    bess_soc = dict(frame.bess_soc_pct) if frame is not None else {}
    bess_power = dict(frame.bess_power_kw) if frame is not None else {}
    for bess in feeder_config.bess_units:
        node_id = f"bess:{bess.name.lower()}"
        bus = str(bess.bus).lower()
        xy = next_offset(bus, node_id)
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
    load_kw_by_name = engine.get_load_kw_by_name()
    smart_meters = dict(frame.smart_meters) if frame is not None else {}
    for load_name, (bus, actual_kw) in sorted(load_kw_by_name.items()):
        node_id = f"load:{load_name.lower()}"
        bus_key = str(bus).lower()
        xy = next_offset(bus_key, node_id)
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
