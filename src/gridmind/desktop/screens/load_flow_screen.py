"""Load Flow default analysis pane: thermal + three-phase voltage plots."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    FAULT_CRITICAL,
    OPEN_BREAKER_GREEN,
    WARNING_RANGE_A,
)
from gridmind.desktop.widgets import make_plot
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge


class LoadFlowScreen(BaseScreen):
    """ETAP Sample 1 default plots: hot-spot temperature + bus voltages."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.hotspot_plot = make_plot(
            title="Transformer Hot-Spot Temperature (°C)",
            left_label="Temp (°C)",
            bottom_label="Time (Steps)",
            legend=True,
            min_height=170,
        )
        self.voltage_plot = make_plot(
            title="Three-Phase Bus Voltage (p.u.)",
            left_label="Voltage (p.u.)",
            bottom_label="Bus Index",
            legend=True,
            min_height=170,
        )
        layout.addWidget(self.hotspot_plot, 1)
        layout.addWidget(self.voltage_plot, 1)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        history = list(bundle.history)
        plot_item = self.hotspot_plot.getPlotItem()
        plot_item.clear()
        plot_item.addLegend()
        xs = [float(entry.sim_step) for entry in history]
        ys = [float(entry.transformer_hot_spot_c) for entry in history]
        if xs:
            plot_item.plot(
                xs,
                ys,
                pen=pg.mkPen(FAULT_CRITICAL, width=2.0),
                name="System Hot-Spot",
            )
        last_x = xs[-1] if xs else 0.0
        assets = (
            list(bundle.fleet.assets)
            if bundle.fleet is not None
            else list(bundle.latest_output.transformer_risks)
            if bundle.latest_output is not None
            else []
        )
        prioritized = sorted(
            assets,
            key=lambda item: (item.asset_id not in ("xfm1", "sub"), item.asset_id),
        )
        palette = (FAULT_CRITICAL, ACCENT, OPEN_BREAKER_GREEN)
        max_y = max([130.0, *ys])
        for index, risk in enumerate(prioritized[:3]):
            hot = float(risk.hot_spot_c)
            pred60 = (
                float(risk.predicted_hotspot_60m_c)
                if risk.predicted_hotspot_60m_c is not None
                else hot
            )
            pred120 = (
                float(risk.predicted_hotspot_120m_c)
                if risk.predicted_hotspot_120m_c is not None
                else pred60
            )
            color = palette[index % len(palette)]
            plot_item.plot(
                [last_x, last_x + 4.0, last_x + 8.0],
                [hot, pred60, pred120],
                pen=pg.mkPen(color, width=1.8),
                name=risk.asset_id,
            )
            max_y = max(max_y, hot, pred60, pred120)
        for limit, color in ((110.0, WARNING_RANGE_A), (120.0, FAULT_CRITICAL)):
            line = pg.InfiniteLine(
                pos=limit,
                angle=0,
                pen=pg.mkPen(color, width=1.2, style=Qt.PenStyle.DashLine),
            )
            plot_item.addItem(line)
        plot_item.setYRange(0.0, max(140.0, max_y + 12.0))
        if xs:
            plot_item.setXRange(xs[0], max(xs[-1] + 8.0, 8.0))

        v_item = self.voltage_plot.getPlotItem()
        v_item.clear()
        v_item.addLegend()
        buses = sorted(
            bundle.observability.buses, key=lambda item: item.bus_id
        )
        if buses:
            bus_xs = [float(index) for index in range(len(buses))]
            phase_colors = {"A": ACCENT, "B": FAULT_CRITICAL, "C": OPEN_BREAKER_GREEN}
            for phase in ("A", "B", "C"):
                values: list[float] = []
                for bus in buses:
                    value = bus.estimated_v_pu.get(phase)
                    values.append(float(value) if value is not None else float("nan"))
                v_item.plot(
                    bus_xs,
                    values,
                    pen=pg.mkPen(phase_colors[phase], width=1.6),
                    name=f"Bus {phase}",
                )
            v_item.setXRange(0.0, max(1.0, float(len(buses) - 1)))
        for bound, color in ((0.95, WARNING_RANGE_A), (1.05, FAULT_CRITICAL)):
            v_item.addItem(
                pg.InfiniteLine(
                    pos=bound,
                    angle=0,
                    pen=pg.mkPen(color, width=1.1, style=Qt.PenStyle.DashLine),
                )
            )
        v_item.setYRange(0.90, 1.05)
