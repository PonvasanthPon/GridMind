"""Thermal (M1) compact analysis pane for the ETAP Light CAD workstation."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.desktop.widgets import configure_table, make_plot, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import TransformerRiskEvent


class TransformerScreen(BaseScreen):
    """Fleet table, C57.91 hot-spot + 2h forecast plot and recommendation."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)
        self.summary_label = QLabel("Fleet health: —")
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(8))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.summary_label)
        self.fleet_table = QTableWidget()
        configure_table(
            self.fleet_table,
            ["Asset", "Health", "Loading %", "Hot-Spot °C", "Mode", "Risk"],
        )
        self.fleet_table.setMinimumHeight(105)
        self.fleet_table.setMaximumHeight(130)
        layout.addWidget(self.fleet_table)
        self.hotspot_plot = make_plot(
            title="IEEE C57.91 Hot-Spot & 2-Hour Forecast",
            left_label="Hot-spot (°C)",
            bottom_label="Simulation step",
            legend=True,
            min_height=165,
        )
        layout.addWidget(self.hotspot_plot, 1)
        self.recommendation_label = QLabel(
            "No active thermal risk — maintain IEEE C57.91-2011 monitoring."
        )
        self.recommendation_label.setWordWrap(True)
        self.recommendation_label.setFont(mono_font(8))
        self.recommendation_label.setStyleSheet(
            "background-color: #FFFFFF; border: 1px solid #C5CEDB; padding: 5px;"
        )
        layout.addWidget(self.recommendation_label)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        fleet = bundle.fleet
        assets: list[TransformerRiskEvent] = (
            list(fleet.assets) if fleet is not None else []
        )
        if not assets and bundle.latest_output is not None:
            assets = list(bundle.latest_output.transformer_risks)
        assets.sort(key=lambda item: (item.health_index, item.asset_id))
        if assets:
            set_table_rows(
                self.fleet_table,
                [
                    [
                        risk.asset_id,
                        f"{risk.health_index:.1f}",
                        f"{risk.load_factor_k * 100.0:.1f}",
                        f"{risk.hot_spot_c:.1f}",
                        risk.fault_mode.value,
                        risk.risk_level.value,
                    ]
                    for risk in assets
                ],
            )
        else:
            set_table_rows(
                self.fleet_table,
                [["—", "—", "—", "—", "NO_TELEMETRY", "NORMAL"]],
            )
        self.fleet_table.resizeColumnsToContents()
        self.fleet_table.horizontalHeader().setStretchLastSection(True)
        worst = max(assets, key=lambda item: item.hot_spot_c) if assets else None
        if fleet is not None:
            self.summary_label.setText(
                f"Fleet min {fleet.fleet_min_health_index:.2f} · "
                f"mean {fleet.fleet_mean_health_index:.2f} · "
                f"at-risk {fleet.assets_at_risk_count}/{fleet.total_assets} · "
                f"step {fleet.sim_step}"
            )
        if worst is not None:
            minutes = (
                f"{worst.estimated_minutes_to_120c:.0f} min"
                if worst.estimated_minutes_to_120c is not None
                else "not projected"
            )
            self.recommendation_label.setText(
                f"{worst.asset_id}: {worst.inspection_action} — "
                f"{worst.diagnostic_rationale or 'C57.91 thermal assessment'} | "
                f"headroom {worst.recommended_headroom_kva:.1f} kVA | "
                f"to 120 °C: {minutes} | mode {worst.fault_mode.value}"
            )
        else:
            self.recommendation_label.setText(
                "No active thermal risk — maintain IEEE C57.91-2011 monitoring."
            )
        plot_item = self.hotspot_plot.getPlotItem()
        plot_item.clear()
        plot_item.addLegend()
        history = list(bundle.history)
        xs = [float(entry.sim_step) for entry in history]
        ys = [float(entry.transformer_hot_spot_c) for entry in history]
        if xs:
            plot_item.plot(
                xs,
                ys,
                pen=pg.mkPen(FAULT_CRITICAL, width=2.0),
                name="Hot-spot °C",
            )
        if history and worst is not None:
            last_x = xs[-1]
            fx = [last_x]
            fy = [ys[-1]]
            if worst.predicted_hotspot_60m_c is not None:
                fx.append(last_x + 4.0)
                fy.append(float(worst.predicted_hotspot_60m_c))
            if worst.predicted_hotspot_120m_c is not None:
                fx.append(last_x + 8.0)
                fy.append(float(worst.predicted_hotspot_120m_c))
            if len(fx) > 1:
                plot_item.plot(
                    fx,
                    fy,
                    pen=pg.mkPen(ACCENT, width=1.8, style=Qt.PenStyle.DashLine),
                    name="2h forecast",
                )
        for limit, color in ((110.0, WARNING_RANGE_A), (120.0, FAULT_CRITICAL)):
            plot_item.addItem(
                pg.InfiniteLine(
                    pos=limit,
                    angle=0,
                    pen=pg.mkPen(color, width=1.1, style=Qt.PenStyle.DashLine),
                )
            )
        max_y = max([130.0, *ys])
        plot_item.setYRange(0.0, max(140.0, max_y + 10.0))
