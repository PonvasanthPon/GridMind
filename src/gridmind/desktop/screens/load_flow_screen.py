"""Load Flow default analysis pane: C57.91 forecast + 3-phase voltage plots."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from gridmind.desktop.plotting import (
    plot_hotspot_forecast,
    plot_three_phase_profile,
)
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.widgets import make_plot
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import TransformerRiskEvent


class LoadFlowScreen(BaseScreen):
    """ETAP Sample 1 default plots: C57.91 forecast + three-phase voltage."""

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
            title="Transformer Hot-Spot & 2-Hour Forecast (°C)",
            left_label="Temp (°C)",
            bottom_label="Time (min)",
            legend=True,
            min_height=170,
        )
        self.voltage_plot = make_plot(
            title="Three-Phase Bus Voltage Profile (p.u.)",
            left_label="Voltage (p.u.)",
            bottom_label="Bus ID",
            legend=True,
            min_height=170,
            rotate_bottom_ticks=-35.0,
        )
        layout.addWidget(self.hotspot_plot, 1)
        layout.addWidget(self.voltage_plot, 1)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        assets: list[TransformerRiskEvent] = (
            list(bundle.fleet.assets)
            if bundle.fleet is not None
            else list(bundle.latest_output.transformer_risks)
            if bundle.latest_output is not None
            else []
        )
        by_id = {risk.asset_id: risk for risk in assets}
        ordered = [by_id[key] for key in ("xfm1", "sub") if key in by_id]
        if len(ordered) < 2:
            for risk in sorted(
                assets, key=lambda item: (-item.hot_spot_c, item.asset_id)
            ):
                if risk not in ordered:
                    ordered.append(risk)
                if len(ordered) >= 2:
                    break
        plot_hotspot_forecast(
            self.hotspot_plot.getPlotItem(),
            bundle,
            ordered[:2],
            title="Transformer Hot-Spot & 2-Hour Forecast (°C)",
            columns=2,
        )
        buses = sorted(
            bundle.observability.buses, key=lambda item: item.bus_id
        )
        plot_three_phase_profile(
            self.voltage_plot.getPlotItem(),
            buses,
            title="Three-Phase Bus Voltage Profile (p.u.)",
            y_min=0.90,
            y_max=1.06,
        )
