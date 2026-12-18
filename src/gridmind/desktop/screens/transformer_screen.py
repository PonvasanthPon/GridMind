"""Thermal (M1) compact analysis pane for the ETAP Light CAD workstation."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QLabel,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.plotting import plot_hotspot_forecast
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import TEXT_SECONDARY, mono_font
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
        plot_risks: list[TransformerRiskEvent] = []
        if worst is not None:
            plot_risks.append(worst)
        for risk in assets:
            if risk not in plot_risks and len(plot_risks) < 2:
                plot_risks.append(risk)
        plot_hotspot_forecast(
            self.hotspot_plot.getPlotItem(),
            bundle,
            plot_risks,
            title="IEEE C57.91 Hot-Spot & 2-Hour Forecast (°C)",
            columns=2,
        )
