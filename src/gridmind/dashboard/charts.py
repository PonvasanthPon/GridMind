"""Pure Plotly visualization builders for the GRIDMIND operations console.

Every figure is built from real computed scenario traces / NTL audit payloads;
there are no hardcoded metrics and no Streamlit or OpenDSS imports in this
module, keeping chart generation directly unit-testable under strict mypy.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import networkx as nx
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from gridmind.edge_runtime.ecrio_adapter import (
    GridObservabilityResponse,
    MicrogridScheduleResponse,
    MicrogridStatusResponse,
    ScenarioStepTrace,
    TopologyEdgeView,
)
from gridmind.schemas import (
    DigitalTwinTopologySnapshot,
    DtZoneEnergyBalance,
    EnergyAccountingWaterfall,
    LossClassification,
    NtlAuditEvent,
)

_CLOSED_LINE_COLOR = "#64748b"
_OPEN_SWITCH_COLOR = "#f59e0b"
_HIGHLIGHT_COLOR = "#06b6d4"
_NTL_CRIMSON = "#dc2626"
_NTL_AMBER = "#f59e0b"
_NTL_OTHER = "#94a3b8"


def _deterministic_layout(graph: nx.Graph) -> dict[str, tuple[float, float]]:
    """Deterministic force-directed layout using only stable graph iteration."""
    nodes = sorted(str(node) for node in graph.nodes)
    count = len(nodes)
    if count == 0:
        return {}
    if count == 1:
        return {nodes[0]: (0.0, 0.0)}
    positions: dict[str, tuple[float, float]] = {
        node: (
            math.cos(2.0 * math.pi * index / count),
            math.sin(2.0 * math.pi * index / count),
        )
        for index, node in enumerate(nodes)
    }
    edges = [(str(u), str(v)) for u, v, _data in graph.edges(data=True) if u != v]
    area = max(1.0, float(count))
    k = math.sqrt(4.0 / area)
    iterations = 55
    for iteration in range(iterations):
        dx_map = {node: 0.0 for node in nodes}
        dy_map = {node: 0.0 for node in nodes}
        for index, node_a in enumerate(nodes):
            ax, ay = positions[node_a]
            for node_b in nodes[index + 1 :]:
                bx, by = positions[node_b]
                dx = ax - bx
                dy = ay - by
                distance = math.hypot(dx, dy)
                if distance < 1e-6:
                    dx, dy, distance = 1e-3, 1e-3, math.sqrt(2e-6)
                repulsion = (k * k) / distance
                ux, uy = dx / distance, dy / distance
                dx_map[node_a] += ux * repulsion
                dy_map[node_a] += uy * repulsion
                dx_map[node_b] -= ux * repulsion
                dy_map[node_b] -= uy * repulsion
        for node_u, node_v in edges:
            if node_u not in positions or node_v not in positions:
                continue
            ux_pos, uy_pos = positions[node_u]
            vx_pos, vy_pos = positions[node_v]
            dx = ux_pos - vx_pos
            dy = uy_pos - vy_pos
            distance = math.hypot(dx, dy)
            if distance < 1e-6:
                continue
            attraction = (distance * distance) / k
            fx, fy = dx / distance * attraction, dy / distance * attraction
            dx_map[node_u] -= fx
            dy_map[node_u] -= fy
            dx_map[node_v] += fx
            dy_map[node_v] += fy
        temperature = max(0.02, 0.25 * (1.0 - iteration / iterations))
        for node in nodes:
            dx = dx_map[node]
            dy = dy_map[node]
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            scale = min(length, temperature) / length
            px, py = positions[node]
            positions[node] = (px + dx * scale, py + dy * scale)
    return positions


def _switch_short_name(name: str) -> str:
    lowered = name.lower()
    for prefix in ("line.", "switch."):
        if lowered.startswith(prefix):
            return name[len(prefix) :]
    return name


def _status_label(value: float) -> str:
    return f"{value:.4f}"


def build_feeder_topology_figure(
    edges: Sequence[TopologyEdgeView],
    bus_voltages_pu: Mapping[str, float],
    *,
    highlighted_switches: Sequence[str] = (),
    title: str = "Feeder Topology & Estimated Bus Voltages",
) -> go.Figure:
    """Interactive topology graph colored by estimated bus voltage (p.u.)."""
    graph: nx.Graph = nx.Graph()
    bus_ids: set[str] = {str(bus) for bus in bus_voltages_pu}
    for edge in edges:
        bus_ids.add(edge.from_bus)
        bus_ids.add(edge.to_bus)
    for bus in sorted(bus_ids):
        graph.add_node(bus)
    for edge in edges:
        if edge.from_bus == edge.to_bus:
            continue
        graph.add_edge(
            edge.from_bus,
            edge.to_bus,
            name=edge.name,
            is_switch=edge.is_switch,
            is_closed=edge.is_closed,
            is_tie=edge.is_tie,
        )
    positions = _deterministic_layout(graph)
    highlighted = {_switch_short_name(name).lower() for name in highlighted_switches}
    highlighted_edges: list[TopologyEdgeView] = []
    open_edges: list[TopologyEdgeView] = []
    closed_edges: list[TopologyEdgeView] = []
    for edge in edges:
        short = _switch_short_name(edge.name).lower()
        if edge.is_switch and (short in highlighted or edge.name.lower() in highlighted):
            highlighted_edges.append(edge)
        elif edge.is_switch and (not edge.is_closed or edge.is_tie):
            open_edges.append(edge)
        else:
            closed_edges.append(edge)

    def _segments(
        group: Sequence[TopologyEdgeView],
    ) -> tuple[list[float | None], list[float | None]]:
        xs: list[float | None] = []
        ys: list[float | None] = []
        for edge in group:
            start = positions.get(edge.from_bus)
            end = positions.get(edge.to_bus)
            if start is None or end is None:
                continue
            xs.extend([start[0], end[0], None])
            ys.extend([start[1], end[1], None])
        return xs, ys

    figure = go.Figure()
    if closed_edges:
        xs, ys = _segments(closed_edges)
        figure.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name="Closed feeder lines",
                line={"color": _CLOSED_LINE_COLOR, "width": 1.6},
                hoverinfo="skip",
            )
        )
    if open_edges:
        xs, ys = _segments(open_edges)
        figure.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name="Open / tie switches",
                line={"color": _OPEN_SWITCH_COLOR, "width": 2.2, "dash": "dash"},
                hoverinfo="skip",
            )
        )
    if highlighted_edges:
        xs, ys = _segments(highlighted_edges)
        figure.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name="FLISR switched lines",
                line={"color": _HIGHLIGHT_COLOR, "width": 4.5},
                hoverinfo="skip",
            )
        )
    nodes = sorted(positions)
    node_x = [positions[node][0] for node in nodes]
    node_y = [positions[node][1] for node in nodes]
    node_voltage = [float(bus_voltages_pu.get(node, 1.0)) for node in nodes]
    node_text = [
        (
            f"Bus: {node} | Est. V: {_status_label(bus_voltages_pu[node])} p.u."
            if node in bus_voltages_pu
            else f"Bus: {node} | Est. V: n/a"
        )
        for node in nodes
    ]
    figure.add_trace(
        go.Scatter(
            x=node_x,
            y=node_y,
            mode="markers",
            name="Estimated bus voltage",
            text=node_text,
            hoverinfo="text",
            marker={
                "size": 11,
                "color": node_voltage,
                "colorscale": "RdYlGn",
                "cmin": 0.90,
                "cmax": 1.10,
                "showscale": True,
                "colorbar": {"title": "V (p.u.)"},
                "line": {"color": "#0f172a", "width": 1},
            },
        )
    )
    figure.update_layout(
        title=title,
        template="plotly_white",
        showlegend=True,
        margin={"l": 20, "r": 20, "t": 55, "b": 20},
        xaxis={"visible": False},
        yaxis={"visible": False, "scaleanchor": "x", "scaleratio": 1},
    )
    return figure


def build_voltage_profile_figure(
    steps: Sequence[ScenarioStepTrace], selected_step: int
) -> go.Figure:
    """Min/max estimated bus voltage trajectory with ANSI C84.1 bands."""
    x_values = [step.sim_step for step in steps]
    min_values = [step.voltage_min_pu for step in steps]
    max_values = [step.voltage_max_pu for step in steps]
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=min_values,
            mode="lines+markers",
            name="V min (p.u.)",
            line={"color": "#2563eb", "width": 2},
        )
    )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=max_values,
            mode="lines+markers",
            name="V max (p.u.)",
            line={"color": "#dc2626", "width": 2},
        )
    )
    if x_values:
        first_x, last_x = x_values[0], x_values[-1]
    else:
        first_x, last_x = 0, 0
    for label, value, color in (
        ("ANSI normal 0.95 p.u.", 0.95, "#16a34a"),
        ("ANSI normal 1.05 p.u.", 1.05, "#16a34a"),
        ("ANSI emergency 0.90 p.u.", 0.90, "#f59e0b"),
        ("ANSI emergency 1.10 p.u.", 1.10, "#f59e0b"),
    ):
        figure.add_trace(
            go.Scatter(
                x=[first_x, last_x],
                y=[value, value],
                mode="lines",
                name=label,
                line={"color": color, "width": 1.2, "dash": "dash"},
            )
        )
    figure.add_trace(
        go.Scatter(
            x=[selected_step, selected_step],
            y=[0.86, 1.14],
            mode="lines",
            name=f"Selected step {selected_step}",
            line={"color": "#475569", "width": 1.6, "dash": "dot"},
        )
    )
    y_candidates = min_values + max_values + [0.90, 0.95, 1.05, 1.10]
    y_min = min(y_candidates) - 0.01
    y_max = max(y_candidates) + 0.01
    figure.update_layout(
        title="Voltage Profile & ANSI C84.1 Bounds",
        template="plotly_white",
        xaxis_title="Simulation Step",
        yaxis_title="Voltage (p.u.)",
        yaxis={"range": [y_min, y_max]},
        hovermode="x unified",
        legend={"orientation": "h", "y": -0.2},
    )
    return figure


def build_transformer_thermal_figure(
    steps: Sequence[ScenarioStepTrace], selected_step: int
) -> go.Figure:
    """IEEE C57.91 thermal trajectory plus dynamic headroom."""
    x_values = [step.sim_step for step in steps]
    top_oil = [step.transformer_top_oil_c for step in steps]
    hot_spot = [step.transformer_hot_spot_c for step in steps]
    headroom = [step.transformer_headroom_kva for step in steps]
    figure = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.65, 0.35],
        vertical_spacing=0.10,
        subplot_titles=("IEEE C57.91 Thermal Trajectory", "Dynamic Headroom (kVA)"),
    )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=top_oil,
            mode="lines+markers",
            name="Top-oil (C)",
            line={"color": "#0ea5e9", "width": 2},
        ),
        row=1,
        col=1,
    )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=hot_spot,
            mode="lines+markers",
            name="Hot-spot (C)",
            line={"color": "#dc2626", "width": 2},
        ),
        row=1,
        col=1,
    )
    if x_values:
        first_x, last_x = x_values[0], x_values[-1]
    else:
        first_x, last_x = 0, 0
    for label, value, color in (
        ("120 C Normal limit", 120.0, "#16a34a"),
        ("130 C Planned Overload limit", 130.0, "#f59e0b"),
        ("140 C Emergency limit", 140.0, "#b91c1c"),
    ):
        figure.add_trace(
            go.Scatter(
                x=[first_x, last_x],
                y=[value, value],
                mode="lines",
                name=label,
                line={"color": color, "width": 1.2, "dash": "dash"},
            ),
            row=1,
            col=1,
        )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=headroom,
            mode="lines+markers",
            name="Recommended headroom (kVA)",
            line={"color": "#7c3aed", "width": 2},
            fill="tozeroy",
            fillcolor="rgba(124, 58, 237, 0.12)",
        ),
        row=2,
        col=1,
    )
    figure.add_trace(
        go.Scatter(
            x=[selected_step, selected_step],
            y=[0.0, max(hot_spot + top_oil + [145.0])],
            mode="lines",
            name=f"Selected step {selected_step}",
            line={"color": "#475569", "width": 1.4, "dash": "dot"},
        ),
        row=1,
        col=1,
    )
    selected_trace = next(
        (step for step in steps if step.sim_step == selected_step), None
    )
    if selected_trace is not None:
        forecast_x: list[float] = [float(selected_step)]
        forecast_y: list[float] = [float(selected_trace.transformer_hot_spot_c)]
        forecast_text: list[str] = ["Current"]
        if selected_trace.transformer_predicted_60m_c is not None:
            forecast_x.append(float(selected_step + 4))
            forecast_y.append(float(selected_trace.transformer_predicted_60m_c))
            forecast_text.append("+60 min projection")
        if selected_trace.transformer_predicted_120m_c is not None:
            forecast_x.append(float(selected_step + 8))
            forecast_y.append(float(selected_trace.transformer_predicted_120m_c))
            forecast_text.append("+120 min projection")
        if len(forecast_x) > 1:
            figure.add_trace(
                go.Scatter(
                    x=forecast_x,
                    y=forecast_y,
                    mode="lines+markers",
                    name="2h Projected Hot-Spot Forecast",
                    text=forecast_text,
                    hoverinfo="text",
                    line={"color": "#f97316", "width": 2.2, "dash": "dash"},
                    marker={
                        "symbol": "diamond",
                        "size": 10,
                        "color": "#f97316",
                        "line": {"color": "#7c2d12", "width": 1},
                    },
                ),
                row=1,
                col=1,
            )
    figure.update_layout(
        title="Transformer Thermal Stress & Headroom",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    return figure


def build_ems_dispatch_figure(
    steps: Sequence[ScenarioStepTrace], selected_step: int
) -> go.Figure:
    """EMS power dispatch stack plus BESS SoC hard-bound subplot."""
    x_values = [step.sim_step for step in steps]
    import_kw = [step.substation_import_kw for step in steps]
    pv_kw = [step.total_pv_kw for step in steps]
    bess_kw = [step.ems_bess_net_kw for step in steps]
    shed_kw = [step.ems_flexible_load_shed_kw for step in steps]
    soc_values = [step.ems_bess_mean_soc_pct for step in steps]
    figure = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.65, 0.35],
        vertical_spacing=0.10,
        subplot_titles=("Power Dispatch (kW)", "Mean BESS SoC (%)"),
    )
    traces = (
        ("Substation import (kW)", import_kw, "#475569"),
        ("PV generation (kW)", pv_kw, "#f59e0b"),
        ("BESS net setpoint (kW)", bess_kw, "#16a34a"),
        ("Flexible load shed (kW)", shed_kw, "#dc2626"),
    )
    for name, y_values, color in traces:
        figure.add_trace(
            go.Scatter(
                x=x_values,
                y=y_values,
                mode="lines",
                name=name,
                line={"color": color, "width": 1.8},
            ),
            row=1,
            col=1,
        )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=soc_values,
            mode="lines+markers",
            name="BESS mean SoC (%)",
            line={"color": "#2563eb", "width": 2},
        ),
        row=2,
        col=1,
    )
    if x_values:
        first_x, last_x = x_values[0], x_values[-1]
    else:
        first_x, last_x = 0, 0
    for label, value, color in (
        ("Hard SoC min 15%", 15.0, "#dc2626"),
        ("Hard SoC max 90%", 90.0, "#f59e0b"),
    ):
        figure.add_trace(
            go.Scatter(
                x=[first_x, last_x],
                y=[value, value],
                mode="lines",
                name=label,
                line={"color": color, "width": 1.2, "dash": "dash"},
            ),
            row=2,
            col=1,
        )
    figure.add_trace(
        go.Scatter(
            x=[selected_step, selected_step],
            y=[0.0, 1.0],
            mode="lines",
            name=f"Selected step {selected_step}",
            line={"color": "#475569", "width": 1.2, "dash": "dot"},
        ),
        row=2,
        col=1,
    )
    figure.update_layout(
        title="Renewable EMS Dispatch & BESS State of Charge",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    return figure


def build_ntl_energy_balance_figure(audit: NtlAuditEvent) -> go.Figure:
    """Waterfall reconciliation of supplied, metered, technical and NTL energy."""
    figure = go.Figure(
        go.Waterfall(
            name="Energy balance (kWh)",
            orientation="v",
            measure=["absolute", "relative", "relative", "total"],
            x=[
                "Energy Supplied (kWh)",
                "- Metered Energy (kWh)",
                "- OpenDSS Technical Losses (kWh)",
                "= Unexplained NTL Residual (kWh)",
            ],
            y=[
                audit.energy_supplied_kwh,
                -audit.energy_metered_kwh,
                -audit.technical_loss_kwh,
                audit.unexplained_residual_kwh,
            ],
            text=[
                f"{audit.energy_supplied_kwh:.1f}",
                f"-{audit.energy_metered_kwh:.1f}",
                f"-{audit.technical_loss_kwh:.1f}",
                f"{audit.unexplained_residual_kwh:.1f} ({audit.unexplained_loss_pct:.2f}%)",
            ],
            textposition="outside",
            increasing={"marker": {"color": _NTL_CRIMSON}},
            decreasing={"marker": {"color": "#16a34a"}},
            totals={"marker": {"color": _NTL_AMBER}},
            connector={"line": {"color": "#94a3b8"}},
        )
    )
    figure.update_layout(
        title="Energy Balance & Unexplained NTL Residual (auto_disconnect=False)",
        template="plotly_white",
        xaxis_title="Energy Component",
        yaxis_title="Energy (kWh)",
        showlegend=False,
    )
    return figure


def build_ntl_suspicious_accounts_figure(audit: NtlAuditEvent) -> go.Figure:
    """Horizontal ranked suspicious-account bar chart (audit-only)."""
    accounts = list(audit.suspicious_accounts)
    meter_ids = [account.meter_id for account in accounts]
    missing_kwh = [account.estimated_missing_kwh for account in accounts]
    colors: list[str] = []
    texts: list[str] = []
    for account in accounts:
        if account.classification is LossClassification.SUSPECTED_NTL:
            colors.append(_NTL_CRIMSON)
        elif account.classification is LossClassification.METER_DRIFT:
            colors.append(_NTL_AMBER)
        else:
            colors.append(_NTL_OTHER)
        texts.append(
            f"{account.classification.value} | score {account.anomaly_score:.2f} | "
            f"{account.estimated_missing_kwh:.1f} kWh | auto_disconnect=False"
        )
    figure = go.Figure(
        go.Bar(
            x=missing_kwh,
            y=meter_ids,
            orientation="h",
            name="Estimated missing energy (kWh)",
            marker={"color": colors},
            text=texts,
            textposition="auto",
            hovertext=texts,
            hoverinfo="text",
        )
    )
    figure.update_layout(
        title="Ranked Suspicious Accounts (auto_disconnect=False - audit only)",
        template="plotly_white",
        xaxis_title="Estimated Missing Energy (kWh)",
        yaxis_title="Meter ID",
        showlegend=False,
    )
    return figure


def build_ntl_accounting_waterfall_figure(
    waterfall: EnergyAccountingWaterfall,
) -> go.Figure:
    """RDSS / DISCOM energy-accounting waterfall separating AT&C vs. NTL."""
    total_cumulative = max(
        0.0,
        waterfall.energy_supplied_kwh
        - waterfall.technical_loss_kwh
        - waterfall.commercial_billing_gap_kwh
        - waterfall.attributed_meter_drift_kwh
        - waterfall.attributed_suspected_ntl_kwh,
    )
    figure = go.Figure(
        go.Waterfall(
            name="RDSS energy accounting (kWh)",
            orientation="v",
            measure=[
                "absolute",
                "relative",
                "relative",
                "relative",
                "relative",
                "total",
            ],
            x=[
                "Supplied (kWh)",
                "- Technical Loss",
                "- Commercial/Billing Gap",
                "- Meter Drift",
                "- Suspected NTL",
                "= Metered / Billed",
            ],
            y=[
                waterfall.energy_supplied_kwh,
                -waterfall.technical_loss_kwh,
                -waterfall.commercial_billing_gap_kwh,
                -waterfall.attributed_meter_drift_kwh,
                -waterfall.attributed_suspected_ntl_kwh,
                total_cumulative,
            ],
            text=[
                f"{waterfall.energy_supplied_kwh:.1f}",
                f"-{waterfall.technical_loss_kwh:.1f} ({waterfall.technical_loss_pct:.2f}%)",
                f"-{waterfall.commercial_billing_gap_kwh:.1f}",
                f"-{waterfall.attributed_meter_drift_kwh:.1f}",
                f"-{waterfall.attributed_suspected_ntl_kwh:.1f} "
                f"({waterfall.suspected_ntl_pct:.2f}%)",
                f"Metered {waterfall.energy_metered_kwh:.1f} / "
                f"Billed {waterfall.energy_billed_kwh:.1f}",
            ],
            textposition="outside",
            increasing={"marker": {"color": _NTL_CRIMSON}},
            decreasing={"marker": {"color": "#16a34a"}},
            totals={"marker": {"color": _NTL_AMBER}},
            connector={"line": {"color": "#94a3b8"}},
        )
    )
    figure.update_layout(
        title=(
            "RDSS Energy-Accounting Waterfall — AT&C "
            f"{waterfall.atc_loss_pct:.2f}% vs Suspected NTL "
            f"{waterfall.suspected_ntl_pct:.2f}% (auto_disconnect=False)"
        ),
        template="plotly_white",
        xaxis_title="Energy Component",
        yaxis_title="Energy (kWh)",
        showlegend=False,
    )
    return figure


def build_ntl_dt_zone_residual_figure(
    dt_zones: Sequence[DtZoneEnergyBalance],
) -> go.Figure:
    """Horizontal DT/lateral-zone residual energy bar chart."""
    ranked = sorted(
        (zone for zone in dt_zones if zone.residual_unaccounted_kwh > 1e-6),
        key=lambda zone: (
            -zone.residual_unaccounted_kwh,
            zone.zone_id,
        ),
    )
    zone_ids = [zone.zone_id for zone in ranked]
    residuals = [zone.residual_unaccounted_kwh for zone in ranked]
    texts = [
        (
            f"{zone.residual_unaccounted_kwh:.1f} kWh | NTL "
            f"{zone.attributed_suspected_ntl_kwh:.1f} | Drift "
            f"{zone.attributed_meter_drift_kwh:.1f} | "
            f"auto_disconnect=False"
        )
        for zone in ranked
    ]
    colors = [
        _NTL_CRIMSON if zone.attributed_suspected_ntl_kwh > 0.0 else _NTL_AMBER
        for zone in ranked
    ]
    figure = go.Figure(
        go.Bar(
            x=residuals,
            y=zone_ids,
            orientation="h",
            name="Zone residual (kWh)",
            marker={"color": colors},
            text=texts,
            textposition="auto",
            hovertext=texts,
            hoverinfo="text",
        )
    )
    layout_kwargs: dict[str, object] = {
        "title": "DT / Lateral-Zone Residual Energy (kWh, auto_disconnect=False)",
        "template": "plotly_white",
        "xaxis_title": "Residual Unaccounted Energy (kWh)",
        "yaxis_title": "DT / Lateral Zone",
        "showlegend": False,
    }
    if not ranked:
        layout_kwargs["annotations"] = [
            {
                "text": "No DT-zone residual energy above threshold",
                "x": 0.5,
                "y": 0.5,
                "xref": "paper",
                "yref": "paper",
                "showarrow": False,
            }
        ]
    figure.update_layout(**layout_kwargs)
    return figure


def build_microgrid_dispatch_figure(
    schedule: MicrogridScheduleResponse,
    status: MicrogridStatusResponse | None = None,
) -> go.Figure:
    """Interactive forward microgrid generation, storage & flexible-load dispatch."""
    steps = list(schedule.steps)
    x_values = [step.step_offset for step in steps]
    pv_kw = [step.pv_forecast_kw for step in steps]
    wind_kw = [step.wind_forecast_kw for step in steps]
    load_kw = [step.load_forecast_kw for step in steps]
    flex_kw = [step.flexible_load_kw for step in steps]
    bess_kw = [step.bess_power_kw for step in steps]
    import_kw = [step.projected_grid_import_kw for step in steps]
    figure = go.Figure()
    for name, y_values, color, dash in (
        ("Solar PV forecast (kW)", pv_kw, "#f59e0b", "solid"),
        ("Wind forecast (kW)", wind_kw, "#0ea5e9", "solid"),
        ("Total demand forecast (kW)", load_kw, "#475569", "solid"),
        ("Flexible load scheduled (kW)", flex_kw, "#8b5cf6", "dot"),
        ("BESS power (+dis / -chg, kW)", bess_kw, "#16a34a", "solid"),
        ("Projected grid import (kW)", import_kw, "#dc2626", "dash"),
    ):
        figure.add_trace(
            go.Scatter(
                x=x_values,
                y=y_values,
                mode="lines+markers",
                name=name,
                line={"color": color, "width": 1.8, "dash": dash},
            )
        )
    title = "Microgrid Generation, Storage & Flexible Load Dispatch"
    if status is not None:
        title += (
            f" (SoC {status.bess_soc_pct:.1f}%, "
            f"EFC {status.bess_efc_cumulative:.4f})"
        )
    figure.update_layout(
        title=title,
        xaxis_title="Step offset (15 min)",
        yaxis_title="Power (kW)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.20},
    )
    return figure


def build_microgrid_forecast_figure(
    schedule: MicrogridScheduleResponse,
) -> go.Figure:
    """4-hour ONNX solar + wind + load forecast and planned schedule view."""
    steps = list(schedule.steps)
    x_values = [step.step_offset for step in steps]
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=[step.pv_forecast_kw for step in steps],
            mode="lines+markers",
            name="PV forecast (kW)",
            line={"color": "#f59e0b", "width": 2},
        )
    )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=[step.wind_forecast_kw for step in steps],
            mode="lines+markers",
            name="Wind forecast (kW)",
            line={"color": "#0ea5e9", "width": 2},
        )
    )
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=[step.load_forecast_kw for step in steps],
            mode="lines+markers",
            name="Load forecast (kW)",
            line={"color": "#475569", "width": 2},
        )
    )
    figure.add_trace(
        go.Bar(
            x=x_values,
            y=[step.projected_grid_import_kw for step in steps],
            name="Projected grid import (kW)",
            marker_color="#dc2626",
            opacity=0.35,
        )
    )
    figure.update_layout(
        title="4-Hour ONNX Forecast & Planned Schedule",
        xaxis_title="Step offset (15 min)",
        yaxis_title="Power (kW)",
        template="plotly_white",
        barmode="overlay",
        legend={"orientation": "h", "y": -0.20},
    )
    return figure


def build_microgrid_soc_figure(
    schedule: MicrogridScheduleResponse,
    status: MicrogridStatusResponse | None = None,
) -> go.Figure:
    """Battery SoC trajectory with hard bounds and offline reserve reference lines."""
    steps = list(schedule.steps)
    x_values = [step.step_offset for step in steps]
    soc_values = [step.projected_soc_pct for step in steps]
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=x_values,
            y=soc_values,
            mode="lines+markers",
            name="Projected SoC (%)",
            line={"color": "#2563eb", "width": 2.2},
        )
    )
    offline_reserve = (
        status.bess_soc_min_effective_pct if status is not None else 25.0
    )
    max_soc = 90.0
    for label, value, color in (
        (f"Effective SoC floor {offline_reserve:.1f}%", offline_reserve, "#dc2626"),
        ("Offline reserve 25%", 25.0, "#7c3aed"),
        (f"Hard SoC max {max_soc:.1f}%", max_soc, "#f59e0b"),
    ):
        figure.add_trace(
            go.Scatter(
                x=x_values if x_values else [0],
                y=[value for _ in (x_values or [0])],
                mode="lines",
                name=label,
                line={"color": color, "width": 1.2, "dash": "dash"},
            )
        )
    figure.update_layout(
        title="Battery Health & Constraint Audit: SoC Trajectory",
        xaxis_title="Step offset (15 min)",
        yaxis_title="State of charge (%)",
        yaxis={"range": [0.0, 100.0]},
        template="plotly_white",
        legend={"orientation": "h", "y": -0.25},
    )
    return figure


def build_grid_bus_voltage_figure(
    observability: GridObservabilityResponse,
) -> go.Figure:
    """Three-phase reconstructed bus voltage profile with ANSI bands.

    Markers distinguish directly measured buses (circles) from pseudo-estimated
    blind spots (triangles); hover text reports sensor source, posterior
    uncertainty and ANSI status.
    """
    buses = list(observability.buses)
    figure = go.Figure()
    colors = {"A": "#2563eb", "B": "#f59e0b", "C": "#16a34a"}
    for phase in ("A", "B", "C"):
        x_values: list[str] = []
        y_values: list[float | None] = []
        symbols: list[str] = []
        hover: list[str] = []
        for bus in buses:
            value = bus.estimated_v_pu.get(phase)
            if value is None:
                continue
            x_values.append(bus.bus_id)
            y_values.append(float(value))
            symbols.append(
                "circle" if bus.observability_tier == "DIRECT_SENSOR" else "triangle-up"
            )
            hover.append(
                f"Bus {bus.bus_id} phase {phase}<br>"
                f"V={float(value):.4f} p.u.<br>"
                f"tier={bus.observability_tier}<br>"
                f"source={bus.sensor_source}<br>"
                f"posterior_sigma={bus.posterior_sigma_pu:.5f} p.u.<br>"
                f"ANSI={bus.ansi_status}<br>"
                f"VUF={bus.vuf_pct:.2f}% V2/V1={bus.v2_v1_ratio:.4f}"
            )
        if x_values:
            figure.add_trace(
                go.Scatter(
                    x=x_values,
                    y=y_values,
                    mode="markers",
                    name=f"V{phase.lower()} (p.u.)",
                    marker={
                        "color": [colors[phase]] * len(x_values),
                        "size": 7,
                        "symbol": symbols,
                        "line": {"width": 0.6, "color": "#0f172a"},
                    },
                    text=hover,
                    hovertemplate="%{text}<extra></extra>",
                )
            )
    x_axis: list[str] = [""] if not buses else [bus.bus_id for bus in buses]
    for value, label, color in (
        (0.95, "ANSI 0.95 p.u. lower", "#dc2626"),
        (1.05, "ANSI 1.05 p.u. upper", "#dc2626"),
        (0.917, "Range B 0.917 p.u.", "#7c3aed"),
        (1.058, "Range B 1.058 p.u.", "#7c3aed"),
    ):
        figure.add_trace(
            go.Scatter(
                x=x_axis,
                y=[value for _ in x_axis],
                mode="lines",
                name=label,
                line={
                    "color": color,
                    "width": 1.1,
                    "dash": "dash" if value in (0.95, 1.05) else "dot",
                },
                hoverinfo="skip",
            )
        )
    figure.update_layout(
        title=(
            "Three-Phase Bus Voltage Profile & Observability Uncertainty "
            f"({observability.feeder_id or 'n/a'})"
        ),
        xaxis_title="Bus ID",
        yaxis_title="Estimated Voltage (p.u.)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.25},
    )
    return figure


_UNIFIED_LOOP_LABELS: dict[str, str] = {
    "M1_TO_M3_THERMAL_RELIEF": "M1 -> M3 Thermal Relief",
    "M4_TO_M3_VOLTAGE_GUARD": "M4 -> M3 Voltage Guard",
    "M4_TO_M1_SENSOR_TRUST": "M4 -> M1 Sensor Trust",
    "M4_TO_M5_BAD_DATA_GUARD": "M4 -> M5 Bad-Data Guard",
    "M2_TO_M3_FAULT_HOLD": "M2 -> M3 Fault Hold",
    "M2_TO_M1_BACKUP_HEADROOM_CHECK": "M2 -> M1 Backup Headroom Check",
    "M3_TO_M5_DER_ACCOUNTING_SYNC": "M3 -> M5 DER Accounting Sync",
}
_UNIFIED_LOOP_COLORS: dict[str, str] = {
    "M1_TO_M3_THERMAL_RELIEF": "#dc2626",
    "M4_TO_M3_VOLTAGE_GUARD": "#2563eb",
    "M4_TO_M1_SENSOR_TRUST": "#0891b2",
    "M4_TO_M5_BAD_DATA_GUARD": "#7c3aed",
    "M2_TO_M3_FAULT_HOLD": "#ea580c",
    "M2_TO_M1_BACKUP_HEADROOM_CHECK": "#b45309",
    "M3_TO_M5_DER_ACCOUNTING_SYNC": "#16a34a",
}


def build_unified_cross_module_loop_figure(
    loop_counts: Mapping[str, int],
) -> go.Figure:
    """Interactive bar chart of active cross-module feedback loop directive counts."""
    codes = [
        *_UNIFIED_LOOP_LABELS.keys(),
        *sorted(code for code in loop_counts if code not in _UNIFIED_LOOP_LABELS),
    ]
    labels = [_UNIFIED_LOOP_LABELS.get(code, code) for code in codes]
    values = [int(loop_counts.get(code, 0)) for code in codes]
    colors = [_UNIFIED_LOOP_COLORS.get(code, "#64748b") for code in codes]
    hover = [
        f"{code}<br>directives={value}" for code, value in zip(codes, values, strict=True)
    ]
    figure = go.Figure(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=[str(value) for value in values],
            textposition="auto",
            hovertext=hover,
            hovertemplate="%{hovertext}<extra></extra>",
        )
    )
    figure.update_layout(
        title="Cross-Module Feedback Loop Directive Counts",
        xaxis_title="Directives fired",
        yaxis_title="Feedback loop (source -> target)",
        template="plotly_white",
        height=360,
        margin={"l": 10, "r": 20, "t": 50, "b": 40},
    )
    return figure


_TWIN_STATUS_COLORS: dict[str, str] = {
    "NORMAL": "#16a34a",
    "WARNING": "#f59e0b",
    "CRITICAL": "#dc2626",
    "FAULTED": "#7f1d1d",
    "OFFLINE": "#64748b",
}
_TWIN_ASSET_SYMBOLS: dict[str, str] = {
    "SUBSTATION": "diamond",
    "TRANSFORMER": "square",
    "BUS": "circle",
    "PV_DER": "triangle-up",
    "WIND_DER": "triangle-right",
    "BESS": "hexagon",
    "CONSUMER_LOAD": "cross",
}


def build_digital_twin_topology_figure(
    snapshot: DigitalTwinTopologySnapshot,
) -> go.Figure:
    """Interactive visual digital twin graph colored by live asset condition."""
    positions = {node.node_id: (float(node.x), float(node.y)) for node in snapshot.nodes}
    edge_groups: dict[str, list[Any]] = {
        "Feeder lines / transformer links": [],
        "Closed sectionalizing switches": [],
        "Open tie / sectionalizing switches": [],
        "Faulted segments": [],
    }
    for edge in snapshot.edges:
        start = positions.get(edge.from_node)
        end = positions.get(edge.to_node)
        if start is None or end is None:
            continue
        if edge.is_faulted_segment:
            group = "Faulted segments"
        elif edge.edge_type in ("SECTIONALIZING_SWITCH", "TIE_SWITCH"):
            group = (
                "Closed sectionalizing switches"
                if edge.is_closed
                else "Open tie / sectionalizing switches"
            )
        else:
            group = "Feeder lines / transformer links"
        edge_groups[group].append(edge)
    figure = go.Figure()
    edge_styles: dict[str, dict[str, Any]] = {
        "Feeder lines / transformer links": {
            "color": "#64748b",
            "width": 1.6,
        },
        "Closed sectionalizing switches": {
            "color": "#2563eb",
            "width": 2.4,
        },
        "Open tie / sectionalizing switches": {
            "color": "#f59e0b",
            "width": 2.6,
            "dash": "dash",
        },
        "Faulted segments": {"color": "#dc2626", "width": 5.0},
    }
    for group_name, group_edges in edge_groups.items():
        if not group_edges:
            continue
        xs: list[float | None] = []
        ys: list[float | None] = []
        for edge in group_edges:
            start = positions[edge.from_node]
            end = positions[edge.to_node]
            xs.extend([start[0], end[0], None])
            ys.extend([start[1], end[1], None])
        figure.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name=group_name,
                line=edge_styles[group_name],
                hoverinfo="skip",
            )
        )
    node_x = [float(node.x) for node in snapshot.nodes]
    node_y = [float(node.y) for node in snapshot.nodes]
    node_colors = [
        _TWIN_STATUS_COLORS.get(str(node.status), "#64748b")
        for node in snapshot.nodes
    ]
    node_symbols = [
        _TWIN_ASSET_SYMBOLS.get(str(node.asset_type), "circle")
        for node in snapshot.nodes
    ]
    node_sizes = [
        17.0 if node.asset_type in ("SUBSTATION", "TRANSFORMER") else 11.0
        for node in snapshot.nodes
    ]
    node_hover = [
        (
            f"<b>{node.label or node.node_id}</b><br>"
            f"Asset: {node.asset_type}<br>"
            f"Status: {node.status}<br>"
            f"Voltage: {node.voltage_pu:.4f} p.u.<br>"
            f"Loading: {node.loading_pct:.1f}%<br>"
            f"Observability: {node.observability_tier}<br>"
            f"Details: {str(node.inspector_details)[:220]}"
        )
        for node in snapshot.nodes
    ]
    figure.add_trace(
        go.Scatter(
            x=node_x,
            y=node_y,
            mode="markers",
            name="Digitised grid assets",
            text=node_hover,
            hoverinfo="text",
            customdata=[
                [node.node_id, str(node.asset_type), str(node.status)]
                for node in snapshot.nodes
            ],
            marker={
                "size": node_sizes,
                "color": node_colors,
                "symbol": node_symbols,
                "line": {"color": "#0f172a", "width": 1.0},
            },
        )
    )
    figure.update_layout(
        title=(
            "Distribution Grid Digital Twin — Live Topology & Asset Condition "
            f"({snapshot.feeder_id or 'n/a'} · step {snapshot.step})"
        ),
        template="plotly_white",
        height=620,
        margin={"l": 20, "r": 20, "t": 55, "b": 20},
        xaxis={"visible": False},
        yaxis={"visible": False, "scaleanchor": "x", "scaleratio": 1},
        legend={"orientation": "h", "y": -0.05},
    )
    return figure
