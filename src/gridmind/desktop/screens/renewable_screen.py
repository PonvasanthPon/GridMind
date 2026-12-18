"""Microgrid EMS (M3) compact analysis pane."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.plotting import reset_plot
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    BACKUP_RESTORED_ALT,
    FAULT_CRITICAL,
    OPEN_BREAKER_GREEN,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.desktop.widgets import (
    LegendEntry,
    configure_table,
    make_plot,
    set_table_rows,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.edge_runtime.ecrio_adapter import MicrogridModeRequest


class RenewableScreen(BaseScreen):
    """4-hour ONNX forecast + BESS SoC plots and offline autonomy controls."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.cloud_checkbox = QCheckBox("Cloud Connected")
        self.cloud_checkbox.setChecked(True)
        controls.addWidget(self.cloud_checkbox)
        controls.addWidget(QLabel("SoC Reserve:"))
        self.reserve_slider = QSlider(Qt.Orientation.Horizontal)
        self.reserve_slider.setRange(15, 50)
        self.reserve_slider.setValue(25)
        self.reserve_slider.setFixedWidth(110)
        controls.addWidget(self.reserve_slider)
        self.reserve_label = QLabel("25%")
        self.reserve_label.setProperty("role", "mono")
        self.reserve_label.setFont(mono_font(8))
        controls.addWidget(self.reserve_label)
        self.apply_mode_button = QPushButton("Apply Mode")
        self.apply_mode_button.setProperty("accent", "true")
        controls.addWidget(self.apply_mode_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        self.offline_banner = QLabel("CLOUD CONNECTED · online advisory sync active")
        self.offline_banner.setProperty("role", "mono")
        self.offline_banner.setFont(mono_font(7))
        self.offline_banner.setStyleSheet(
            f"color: {ACCENT}; border: 1px solid {ACCENT}; padding: 3px 5px;"
        )
        self.offline_banner.setWordWrap(True)
        layout.addWidget(self.offline_banner)

        self.dispatch_plot = make_plot(
            title="4-Hour Solar + Wind + Load ONNX Forecast & BESS Dispatch",
            left_label="Power (kW)",
            bottom_label="Horizon step (+15 min)",
            legend=True,
            min_height=140,
        )
        layout.addWidget(self.dispatch_plot, 1)
        self.soc_plot = make_plot(
            title="BESS SoC Trajectory & Reserve Bounds",
            left_label="SoC (%)",
            bottom_label="Horizon step",
            legend=False,
            min_height=120,
        )
        layout.addWidget(self.soc_plot, 1)

        self.comparison_table = QTableWidget()
        configure_table(
            self.comparison_table,
            ["Metric", "Without GRIDMIND", "With GRIDMIND", "Delta"],
        )
        self.comparison_table.setMinimumHeight(140)
        self.comparison_table.setMaximumHeight(165)
        layout.addWidget(self.comparison_table)
        self.status_label = QLabel("Operating condition: —")
        self.status_label.setProperty("role", "mono")
        self.status_label.setFont(mono_font(7))
        self.status_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.status_label)

        self.reserve_slider.valueChanged.connect(self._on_reserve_changed)
        self.apply_mode_button.clicked.connect(self.apply_microgrid_mode)

    def _on_reserve_changed(self, value: int) -> None:
        self.reserve_label.setText(f"{value}%")

    def apply_microgrid_mode(self) -> None:
        self.engine.set_microgrid_mode(
            MicrogridModeRequest(
                cloud_connected=self.cloud_checkbox.isChecked(),
                offline_soc_reserve_pct=float(self.reserve_slider.value()),
                operator_id="operator-1",
                reason="ETAP CAD microgrid pane",
            )
        )

    def set_cloud_connected(self, connected: bool) -> None:
        self.cloud_checkbox.setChecked(connected)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        status = bundle.microgrid_status
        schedule = bundle.microgrid_schedule
        plan = (
            bundle.latest_output.dispatch_plan
            if bundle.latest_output is not None
            else None
        )
        self.cloud_checkbox.blockSignals(True)
        self.cloud_checkbox.setChecked(status.cloud_connected)
        self.cloud_checkbox.blockSignals(False)
        self.status_label.setText(
            f"{status.operating_condition} · PV {status.pv_dispatched_kw:.1f} kW · "
            f"Wind {status.wind_dispatched_kw:.1f} kW · BESS {status.bess_power_kw:+.1f} kW · "
            f"SoC {status.bess_soc_pct:.1f}% · MILP {status.milp_solve_ms:.2f} ms"
        )
        if status.cloud_connected:
            self.offline_banner.setText(
                f"CLOUD CONNECTED · effective SoC floor "
                f"{status.bess_soc_min_effective_pct:.1f}% · pending "
                f"{status.pending_offline_advisories}"
            )
            self.offline_banner.setStyleSheet(
                f"color: {ACCENT}; border: 1px solid {ACCENT}; padding: 3px 5px;"
            )
        else:
            self.offline_banner.setText(
                f"LOCAL_EDGE_AUTONOMOUS · zero cloud calls · offline SoC reserve "
                f"{self.reserve_slider.value()}% · effective floor "
                f"{status.bess_soc_min_effective_pct:.1f}% · pending WAL "
                f"{status.pending_offline_advisories}"
            )
            self.offline_banner.setStyleSheet(
                f"color: {WARNING_RANGE_A}; border: 1px solid {WARNING_RANGE_A}; "
                "background-color: #FEF3C7; padding: 3px 5px;"
            )
        steps = list(schedule.steps)
        plot_item = self.dispatch_plot.getPlotItem()
        reset_plot(plot_item, legend_columns=2)
        dispatch_values: list[float] = []
        if steps:
            xs = [float(step.step_offset) for step in steps]
            pv_values = [float(step.pv_forecast_kw) for step in steps]
            wind_values = [float(step.wind_forecast_kw) for step in steps]
            load_values = [float(step.load_forecast_kw) for step in steps]
            bess_values = [float(step.bess_power_kw) for step in steps]
            dispatch_values.extend(
                pv_values + wind_values + load_values + bess_values
            )
            plot_item.plot(
                xs,
                pv_values,
                pen=pg.mkPen(OPEN_BREAKER_GREEN, width=1.8),
                name="PV forecast",
            )
            plot_item.plot(
                xs,
                wind_values,
                pen=pg.mkPen(BACKUP_RESTORED_ALT, width=1.8),
                name="Wind forecast",
            )
            plot_item.plot(
                xs,
                load_values,
                pen=pg.mkPen(ACCENT, width=1.8),
                name="Load forecast",
            )
            plot_item.plot(
                xs,
                bess_values,
                pen=pg.mkPen(WARNING_RANGE_A, width=1.8),
                name="BESS",
            )
        if dispatch_values:
            low = min(dispatch_values)
            high = max(dispatch_values)
            pad = max(high - low, 1.0) * 0.12
            plot_item.setYRange(low - pad, high + pad)
        self.dispatch_plot.refresh_legend_from_plot()
        soc_item = self.soc_plot.getPlotItem()
        reset_plot(soc_item)
        soc_values: list[float] = []
        if steps:
            xs = [float(step.step_offset) for step in steps]
            soc_values = [float(step.projected_soc_pct) for step in steps]
            soc_item.plot(
                xs,
                soc_values,
                pen=pg.mkPen(OPEN_BREAKER_GREEN, width=2.0),
                name="Projected SoC",
            )
        min_bound = float(status.bess_soc_min_effective_pct)
        offline_reserve = float(self.reserve_slider.value())
        for value, color in (
            (min_bound, OPEN_BREAKER_GREEN),
            (90.0, FAULT_CRITICAL),
            (offline_reserve, WARNING_RANGE_A),
        ):
            soc_item.addItem(
                pg.InfiniteLine(
                    pos=value,
                    angle=0,
                    pen=pg.mkPen(color, width=1.0, style=Qt.PenStyle.DashLine),
                )
            )
            soc_values.append(float(value))
        if soc_values:
            low = min(soc_values)
            high = max(soc_values)
            pad = max(high - low, 5.0) * 0.12
            soc_item.setYRange(max(0.0, low - pad), min(105.0, high + pad))
        else:
            soc_item.setYRange(0.0, 105.0)
        self.soc_plot.set_legend(
            [
                LegendEntry("SoC", OPEN_BREAKER_GREEN),
                LegendEntry("Min SoC", OPEN_BREAKER_GREEN, True),
                LegendEntry("90% ceiling", FAULT_CRITICAL, True),
                LegendEntry("Offline reserve", WARNING_RANGE_A, True),
            ]
        )
        with_peak = max(
            (float(step.projected_grid_import_kw) for step in steps), default=0.0
        )
        if with_peak <= 0.0 and bundle.history:
            with_peak = float(bundle.history[-1].substation_import_kw)
        reduction = float(plan.expected_peak_reduction_pct) if plan is not None else 0.0
        without_peak = with_peak
        if plan is not None and plan.predicted_load_kw:
            pv_list = list(plan.predicted_pv_kw)
            wind_list = (
                list(plan.predicted_wind_kw)
                if plan.predicted_wind_kw
                else [0.0] * len(plan.predicted_load_kw)
            )
            net_loads = [
                max(
                    0.0,
                    float(load)
                    - (float(pv_list[i]) if i < len(pv_list) else 0.0)
                    - (float(wind_list[i]) if i < len(wind_list) else 0.0),
                )
                for i, load in enumerate(plan.predicted_load_kw)
            ]
            if net_loads:
                without_peak = max(net_loads)
        elif 0.0 < reduction < 99.0:
            without_peak = with_peak / (1.0 - reduction / 100.0)
        transformer_kva = 0.0
        for node in bundle.topology.nodes:
            if node.asset_type == "TRANSFORMER":
                detail_value = node.inspector_details.get("load_kva")
                if isinstance(detail_value, (int, float)) and not isinstance(
                    detail_value, bool
                ):
                    transformer_kva = max(transformer_kva, float(detail_value))
        without_kva = transformer_kva
        if 0.0 < reduction < 99.0:
            without_kva = transformer_kva / (1.0 - reduction / 100.0)
        without_cost = (
            float(plan.baseline_energy_cost_usd)
            if plan is not None
            else float(status.cumulative_cost_usd) - float(status.cumulative_savings_usd)
        )
        with_cost = (
            float(plan.energy_cost_usd)
            if plan is not None
            else float(status.cumulative_cost_usd)
        )
        savings = (
            float(plan.cost_savings_usd)
            if plan is not None
            else float(status.cumulative_savings_usd)
        )
        shifted = 0.0
        if plan is not None:
            for values in plan.flexible_load_shifted_kw.values():
                shifted += sum(float(value) for value in values)
        else:
            shifted = float(status.flexible_load_shifted_kw)
        rows: list[list[object]] = [
            [
                "Peak import (kW)",
                f"{without_peak:.1f}",
                f"{with_peak:.1f}",
                f"{with_peak - without_peak:+.1f}",
            ],
            [
                "Peak transformer (kVA)",
                f"{without_kva:.1f}",
                f"{transformer_kva:.1f}",
                f"{transformer_kva - without_kva:+.1f}",
            ],
            [
                "ToU energy cost ($)",
                f"{without_cost:.2f}",
                f"{with_cost:.2f}",
                f"{with_cost - without_cost:+.2f}",
            ],
            ["ToU savings ($)", "0.00", f"{savings:.2f}", f"{savings:+.2f}"],
            [
                "Flexible load shifted (kWh)",
                "0.0",
                f"{shifted:.2f}",
                f"{shifted:+.2f}",
            ],
            [
                "Cumulative BESS EFC",
                "0.0000",
                f"{status.bess_efc_cumulative:.4f}",
                f"{status.bess_efc_cumulative:+.4f}",
            ],
            [
                "Renewable curtailment (kWh)",
                "0.00",
                f"{status.total_curtailment_kwh:.2f}",
                f"{status.total_curtailment_kwh:+.2f}",
            ],
        ]
        set_table_rows(self.comparison_table, rows)
        self.comparison_table.resizeColumnsToContents()
        self.comparison_table.horizontalHeader().setStretchLastSection(True)
