"""Screen 3 — Module 1 Transformer Thermal Analytics."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.desktop.widgets import (
    KpiCard,
    color_for_health,
    configure_table,
    make_plot,
    set_table_rows,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import TransformerRiskEvent


class TransformerScreen(BaseScreen):
    """Fleet table, IEEE C57.91 hot-spot + 2h forecast plot and recommendation."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("Transformer Analytics — Module 1 Thermal Intelligence")
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.summary_label = QLabel("Fleet health: —")
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(9))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        header.addWidget(self.summary_label)
        layout.addLayout(header)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        self.worst_hotspot_card = KpiCard("Worst Hot-Spot", unit="°C")
        self.max_loading_card = KpiCard("Max Loading", unit="%")
        self.min_health_card = KpiCard("Fleet Min Health", unit="/100")
        self.assets_at_risk_card = KpiCard("Assets At Risk")
        for card in (
            self.worst_hotspot_card,
            self.max_loading_card,
            self.min_health_card,
            self.assets_at_risk_card,
        ):
            kpi_row.addWidget(card)
        layout.addLayout(kpi_row)

        self.fleet_table = QTableWidget()
        configure_table(
            self.fleet_table,
            [
                "Asset",
                "Health",
                "Band",
                "Loading %",
                "Hot-Spot °C",
                "Top-Oil °C",
                "Cum %LoL",
                "Fault Mode",
                "Risk",
                "Min to 120 °C",
            ],
        )
        self.fleet_table.setMinimumHeight(150)
        self.fleet_table.setMaximumHeight(210)
        layout.addWidget(self.fleet_table)

        self.hotspot_plot = make_plot(
            title="IEEE C57.91 Hot-Spot Temperature & 2-Hour Forecast",
            left_label="Hot-spot temperature (°C)",
            bottom_label="Simulation step (15 min/step)",
            legend=True,
            min_height=250,
        )
        layout.addWidget(self.hotspot_plot, 1)

        rec_frame = QFrame()
        rec_frame.setObjectName("Card")
        rec_layout = QVBoxLayout(rec_frame)
        rec_layout.setContentsMargins(12, 8, 12, 8)
        rec_title = QLabel("MAINTENANCE RECOMMENDATION")
        rec_title.setProperty("role", "cardTitle")
        rec_layout.addWidget(rec_title)
        self.recommendation_label = QLabel(
            "No active thermal risk — maintain IEEE C57.91-2011 monitoring."
        )
        self.recommendation_label.setWordWrap(True)
        self.recommendation_label.setFont(mono_font(9))
        rec_layout.addWidget(self.recommendation_label)
        layout.addWidget(rec_frame)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh fleet table, forecast plot and maintenance recommendation."""
        self.last_bundle = bundle
        fleet = bundle.fleet
        assets: list[TransformerRiskEvent] = (
            list(fleet.assets) if fleet is not None else []
        )
        if not assets and bundle.latest_output is not None:
            assets = list(bundle.latest_output.transformer_risks)
        assets.sort(key=lambda item: (item.health_index, item.asset_id))

        if assets:
            rows: list[list[object]] = []
            for risk in assets:
                minutes = (
                    f"{risk.estimated_minutes_to_120c:.0f}"
                    if risk.estimated_minutes_to_120c is not None
                    else "—"
                )
                rows.append(
                    [
                        risk.asset_id,
                        f"{risk.health_index:.1f}",
                        risk.health_band,
                        f"{risk.load_factor_k * 100.0:.1f}",
                        f"{risk.hot_spot_c:.1f}",
                        f"{risk.top_oil_c:.1f}",
                        f"{risk.cumulative_lol_pct:.4f}",
                        risk.fault_mode.value,
                        risk.risk_level.value,
                        minutes,
                    ]
                )
            set_table_rows(self.fleet_table, rows)
        else:
            set_table_rows(
                self.fleet_table,
                [
                    [
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                        "NO_TELEMETRY",
                        "NORMAL",
                        "—",
                    ]
                ],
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
        else:
            self.summary_label.setText(
                "Fleet health: awaiting first simulation step (real-time simulated telemetry)"
            )
        if worst is not None:
            self.worst_hotspot_card.set_value(
                f"{worst.hot_spot_c:.1f}",
                subtitle=f"{worst.asset_id} · {worst.risk_level.value}",
                color=(
                    FAULT_CRITICAL
                    if worst.hot_spot_c >= 120.0
                    else WARNING_RANGE_A
                    if worst.hot_spot_c >= 100.0
                    else ENERGIZED_NORMAL
                ),
            )
            self.max_loading_card.set_value(
                f"{worst.load_factor_k * 100.0:.1f}",
                subtitle="Peak transformer loading",
                color=(
                    FAULT_CRITICAL
                    if worst.load_factor_k >= 1.0
                    else WARNING_RANGE_A
                    if worst.load_factor_k >= 0.85
                    else ENERGIZED_NORMAL
                ),
            )
            self.min_health_card.set_value(
                f"{min(item.health_index for item in assets):.1f}",
                subtitle="Lowest fleet health index",
                color=color_for_health(
                    min(item.health_index for item in assets)
                ),
            )
            self.assets_at_risk_card.set_value(
                str(
                    sum(
                        1
                        for item in assets
                        if item.risk_level.value in ("ELEVATED", "HIGH", "CRITICAL")
                    )
                ),
                subtitle="Elevated / high / critical",
                color=WARNING_RANGE_A,
            )
            minutes = (
                f"{worst.estimated_minutes_to_120c:.0f} min"
                if worst.estimated_minutes_to_120c is not None
                else "not projected in horizon"
            )
            self.recommendation_label.setText(
                f"{worst.asset_id}: {worst.inspection_action} — "
                f"{worst.diagnostic_rationale or 'C57.91 thermal assessment'} | "
                f"recommended headroom {worst.recommended_headroom_kva:.1f} kVA | "
                f"time to 120 °C: {minutes} | "
                f"fault mode: {worst.fault_mode.value}"
            )
        else:
            for card in (
                self.worst_hotspot_card,
                self.max_loading_card,
                self.min_health_card,
                self.assets_at_risk_card,
            ):
                card.set_value("—", subtitle="Run simulation step")
            self.recommendation_label.setText(
                "No active thermal risk — maintain IEEE C57.91-2011 monitoring."
            )

        # Plot history + forecast.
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
                pen=pg.mkPen(ENERGIZED_NORMAL, width=2.2),
                name="Hot-spot °C",
            )
        if history and worst is not None:
            last_x = xs[-1]
            last_y = ys[-1]
            forecast_x = [last_x]
            forecast_y = [last_y]
            if worst.predicted_hotspot_60m_c is not None:
                forecast_x.append(last_x + 4.0)
                forecast_y.append(float(worst.predicted_hotspot_60m_c))
            if worst.predicted_hotspot_120m_c is not None:
                forecast_x.append(last_x + 8.0)
                forecast_y.append(float(worst.predicted_hotspot_120m_c))
            if len(forecast_x) > 1:
                plot_item.plot(
                    forecast_x,
                    forecast_y,
                    pen=pg.mkPen(
                        ACCENT, width=2.0, style=Qt.PenStyle.DashLine
                    ),
                    name="2h forecast",
                )
        warning_line = pg.InfiniteLine(
            pos=110.0,
            angle=0,
            pen=pg.mkPen(
                WARNING_RANGE_A, width=1.2, style=Qt.PenStyle.DashLine
            ),
        )
        critical_line = pg.InfiniteLine(
            pos=120.0,
            angle=0,
            pen=pg.mkPen(
                FAULT_CRITICAL, width=1.4, style=Qt.PenStyle.DashLine
            ),
        )
        plot_item.addItem(warning_line)
        plot_item.addItem(critical_line)
        max_y = max(
            [120.0, *ys, *(float(worst.predicted_hotspot_120m_c or 0.0) for worst in assets)]
        )
        plot_item.setYRange(0.0, max(130.0, max_y + 10.0))
        if xs:
            plot_item.setXRange(xs[0] - 1.0, max(xs[-1] + 9.0, xs[-1] + 1.0))
