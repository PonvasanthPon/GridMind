"""Real engineering chart helpers for GRIDMIND Desktop analysis panes."""

from __future__ import annotations

from collections.abc import Sequence

import pyqtgraph as pg
from PySide6.QtCore import Qt

from gridmind.desktop.theme import (
    ACCENT,
    FAULT_CRITICAL,
    OPEN_BREAKER_GREEN,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
)
from gridmind.desktop.widgets import (
    BusLabelAxisItem,
    plot_container_for,
)
from gridmind.desktop.worker import DesktopStateBundle
from gridmind.schemas import BusObservabilityEntry, TransformerRiskEvent
from gridmind.simulation.thermal_model import C5791Config, TransformerThermalModel

FORECAST_HORIZON_STEPS = 8
FORECAST_STEP_MINUTES = 15.0
PHASE_COLORS: dict[str, str] = {
    "A": ACCENT,
    "B": FAULT_CRITICAL,
    "C": OPEN_BREAKER_GREEN,
}
PHASE_NAMES: dict[str, str] = {
    "A": "Phase A (Va)",
    "B": "Phase B (Vb)",
    "C": "Phase C (Vc)",
}


def reset_plot(
    plot_item: pg.PlotItem, *, legend_columns: int = 2
) -> None:
    """Clear a plot and external legend bar (no floating plot overlays)."""
    del legend_columns
    plot_item.clear()
    container = plot_container_for(plot_item)
    if container is not None:
        container.legend_bar.clear_entries()


def _refresh_external_legend(plot_item: pg.PlotItem) -> None:
    container = plot_container_for(plot_item)
    if container is not None:
        container.refresh_legend_from_plot()


def _set_external_title(plot_item: pg.PlotItem, title: str | None) -> None:
    if not title:
        return
    container = plot_container_for(plot_item)
    if container is not None:
        container.setTitle(title)


def _padded_y_range(
    values: Sequence[float],
    *,
    minimum_floor: float | None = None,
    fraction: float = 0.12,
) -> tuple[float, float]:
    finite = [float(value) for value in values if value == value]
    if not finite:
        return (0.0, 1.0)
    low = min(finite)
    high = max(finite)
    if minimum_floor is not None:
        low = min(low, minimum_floor)
        high = max(high, minimum_floor)
    span = max(high - low, 1e-6)
    pad = span * fraction
    return (low - pad, high + pad)


def build_hotspot_forecast(
    risk: TransformerRiskEvent,
    bundle: DesktopStateBundle,
    *,
    horizon_steps: int = FORECAST_HORIZON_STEPS,
    step_minutes: float = FORECAST_STEP_MINUTES,
) -> tuple[list[float], list[float]]:
    """Integrate the real IEEE C57.91 2-hour forward thermal trajectory.

    The live top-oil/hot-spot state, inferred cooling efficiency and M3 load
    forecast trend drive the Clause 7 ODEs without mutating engine state.
    Returns ``(minutes, hot_spot_c)`` from ``0`` to ``+120 min``.
    """
    cfg = C5791Config()
    load_k = max(0.0, float(risk.load_factor_k))
    ratio = (load_k * load_k * cfg.loss_ratio_r + 1.0) / (
        cfg.loss_ratio_r + 1.0
    )
    nominal_rise = float(cfg.rated_top_oil_rise_c * ratio**cfg.oil_exp_n)
    residual = float(risk.thermal_residual_c)
    eta = (
        1.0 / (1.0 + max(0.0, residual) / nominal_rise)
        if nominal_rise > 1e-9
        else 1.0
    )
    eta = min(
        1.0,
        max(float(cfg.forecast_cooling_efficiency_min), eta),
    )
    ambient_c = max(
        0.0,
        min(60.0, float(risk.top_oil_c) - nominal_rise / eta),
    )
    load_ramp = 0.0
    schedule_steps = (
        list(bundle.microgrid_schedule.steps)
        if bundle.microgrid_schedule is not None
        else []
    )
    if len(schedule_steps) >= horizon_steps:
        load_now = float(bundle.microgrid_status.total_load_kw)
        if load_now <= 1e-6 and bundle.history:
            load_now = float(bundle.history[-1].load_kw)
        if load_now > 1e-6:
            target_load = float(
                schedule_steps[horizon_steps - 1].load_forecast_kw
            )
            ratio_end = max(0.0, target_load / load_now)
            load_ramp = (load_k * ratio_end - load_k) / float(
                max(1, horizon_steps - 1)
            )
    model = TransformerThermalModel(risk.asset_id, cfg)
    forecast = model.forecast_thermal_trajectory(
        top_oil_c=float(risk.top_oil_c),
        hot_spot_c=float(risk.hot_spot_c),
        ambient_c=ambient_c,
        load_factor_k=load_k,
        cooling_efficiency=eta,
        horizon_steps=horizon_steps,
        step_minutes=step_minutes,
        load_factor_ramp_per_step=load_ramp,
    )
    xs = [float(index) * step_minutes for index in range(horizon_steps + 1)]
    ys = [float(risk.hot_spot_c), *[float(value) for value in forecast.projected_hotspot_c]]
    if len(ys) < len(xs):
        xs = xs[: len(ys)]
    return xs, ys[: len(xs)]


def plot_hotspot_forecast(
    plot_item: pg.PlotItem,
    bundle: DesktopStateBundle,
    risks: Sequence[TransformerRiskEvent],
    *,
    title: str | None = None,
    columns: int = 2,
) -> None:
    """Plot C57.91 2-hour forecast curves, live points and dashed limits."""
    reset_plot(plot_item, legend_columns=columns)
    _set_external_title(plot_item, title)
    plot_item.setLabel("left", "Hot-spot (°C)", color=TEXT_SECONDARY)
    plot_item.setLabel(
        "bottom", "Time (min) — 0 = now, +120 min forecast", color=TEXT_SECONDARY
    )
    palette = (ACCENT, OPEN_BREAKER_GREEN, WARNING_RANGE_A, FAULT_CRITICAL)
    plot_values: list[float] = [0.0, 110.0, 120.0]
    for index, risk in enumerate(list(risks)[:3]):
        color = palette[index % len(palette)]
        xs, ys = build_hotspot_forecast(risk, bundle)
        if not xs:
            continue
        plot_item.plot(
            xs,
            ys,
            pen=pg.mkPen(color, width=2.0),
            name=risk.asset_id,
        )
        plot_item.plot(
            [xs[0]],
            [ys[0]],
            pen=None,
            symbol="o",
            symbolSize=7,
            symbolBrush=color,
            symbolPen=pg.mkPen("#FFFFFF", width=1.0),
        )
        plot_values.extend(float(value) for value in ys)
    for limit, color, label in (
        (110.0, WARNING_RANGE_A, "110 °C (Warning)"),
        (120.0, FAULT_CRITICAL, "120 °C (Critical)"),
    ):
        line = pg.InfiniteLine(
            pos=limit,
            angle=0,
            pen=pg.mkPen(color, width=1.2, style=Qt.PenStyle.DashLine),
        )
        plot_item.addItem(line)
        plot_item.plot(
            [],
            [],
            pen=pg.mkPen(color, width=1.2, style=Qt.PenStyle.DashLine),
            name=label,
        )
    y_low, y_high = _padded_y_range(plot_values, minimum_floor=0.0)
    plot_item.setYRange(max(0.0, y_low), y_high)
    plot_item.setXRange(0.0, 120.0)
    plot_item.getAxis("bottom").setTicks(
        [
            [
                (0.0, "0"),
                (30.0, "30"),
                (60.0, "60"),
                (90.0, "90"),
                (120.0, "120"),
            ]
        ]
    )
    _refresh_external_legend(plot_item)


def plot_three_phase_profile(
    plot_item: pg.PlotItem,
    buses: Sequence[BusObservabilityEntry],
    *,
    title: str | None = None,
    y_min: float = 0.90,
    y_max: float = 1.06,
) -> None:
    """Plot 3-phase bus voltages with real bus-ID ticks and point markers."""
    reset_plot(plot_item, legend_columns=3)
    _set_external_title(plot_item, title)
    plot_item.setLabel("left", "Voltage (p.u.)", color=TEXT_SECONDARY)
    plot_item.setLabel("bottom", "Bus ID", color=TEXT_SECONDARY)
    all_values: list[float] = [0.95, 1.05]
    if buses:
        xs = [float(index) for index in range(len(buses))]
        for phase in ("A", "B", "C"):
            color = PHASE_COLORS[phase]
            values = [
                float(bus.estimated_v_pu[phase])
                if phase in bus.estimated_v_pu
                else float("nan")
                for bus in buses
            ]
            all_values.extend(
                float(value) for value in values if value == value
            )
            plot_item.plot(
                xs,
                values,
                pen=pg.mkPen(color, width=1.6),
                symbol="o",
                symbolSize=5,
                symbolBrush=color,
                symbolPen=color,
                connect="finite",
                name=PHASE_NAMES[phase],
            )
        axis = plot_item.getAxis("bottom")
        ticks = [(float(index), bus.bus_id) for index, bus in enumerate(buses)]
        axis.setTicks([ticks])
        if isinstance(axis, BusLabelAxisItem):
            axis.set_bus_labels(
                {index: bus.bus_id for index, bus in enumerate(buses)}
            )
        plot_item.setXRange(-0.8, float(len(buses)) - 0.2)
    for bound, color in (
        (0.95, WARNING_RANGE_A),
        (1.05, FAULT_CRITICAL),
    ):
        plot_item.addItem(
            pg.InfiniteLine(
                pos=bound,
                angle=0,
                pen=pg.mkPen(color, width=1.1, style=Qt.PenStyle.DashLine),
            )
        )
    low_base = min(y_min, min(all_values))
    high_base = max(y_max, max(all_values))
    span = max(high_base - low_base, 1e-6)
    pad = span * 0.12
    plot_item.setYRange(low_base - pad, high_base + pad)
    _refresh_external_legend(plot_item)
