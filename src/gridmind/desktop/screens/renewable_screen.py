"""Screen 5 — Module 3 Renewable & Microgrid EMS Management."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    BACKUP_RESTORED_ALT,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.desktop.widgets import configure_table, make_plot, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.edge_runtime.ecrio_adapter import MicrogridModeRequest


class RenewableScreen(BaseScreen):
    """4-hour ONNX forecast + BESS dispatch plots and offline autonomy controls."""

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
        title = QLabel(
            "Renewable Management — Module 3 ONNX Forecast & HiGHS MILP EMS"
        )
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.status_label = QLabel("Operating condition: —")
        self.status_label.setProperty("role", "mono")
        self.status_label.setFont(mono_font(9))
        self.status_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        header.addWidget(self.status_label)
        layout.addLayout(header)

        controls_frame = QFrame()
        controls_frame.setObjectName("Card")
        controls_layout = QHBoxLayout(controls_frame)
        controls_layout.setContentsMargins(10, 7, 10, 7)
        self.cloud_checkbox = QCheckBox("Cloud Connected")
        self.cloud_checkbox.setChecked(True)
        controls_layout.addWidget(self.cloud_checkbox)
        controls_layout.addWidget(QLabel("Offline SoC Reserve:"))
        self.reserve_slider = QSlider(Qt.Orientation.Horizontal)
        self.reserve_slider.setRange(15, 50)
        self.reserve_slider.setValue(25)
        self.reserve_slider.setFixedWidth(160)
        controls_layout.addWidget(self.reserve_slider)
        self.reserve_label = QLabel("25%")
        self.reserve_label.setProperty("role", "mono")
        self.reserve_label.setFont(mono_font(9))
        controls_layout.addWidget(self.reserve_label)
        self.apply_mode_button = QPushButton("Apply Microgrid Mode")
        self.apply_mode_button.setProperty("accent", "true")
        controls_layout.addWidget(self.apply_mode_button)
        controls_layout.addStretch(1)
        layout.addWidget(controls_frame)

        self.offline_banner = QLabel(
            "CLOUD CONNECTED · online advisory sync active"
        )
        self.offline_banner.setProperty("role", "mono")
        self.offline_banner.setFont(mono_font(9))
        self.offline_banner.setStyleSheet(
            f"color: {ACCENT}; border: 1px solid {ACCENT}; border-radius: 4px; padding: 5px 8px;"
        )
        layout.addWidget(self.offline_banner)

        plots_row = QHBoxLayout()
        plots_row.setSpacing(8)
        self.dispatch_plot = make_plot(
            title="4-Hour Solar + Wind + Load ONNX Forecast & BESS Dispatch",
            left_label="Power (kW)",
            bottom_label="Horizon step (+15 min)",
            legend=True,
            min_height=230,
        )
        self.soc_plot = make_plot(
            title="BESS SoC Trajectory & Reserve Bounds",
            left_label="SoC (%)",
            bottom_label="Horizon step (+15 min)",
            legend=False,
            min_height=230,
        )
        plots_row.addWidget(self.dispatch_plot, 3)
        plots_row.addWidget(self.soc_plot, 2)
        layout.addLayout(plots_row, 3)

        comparison_box = QFrame()
        comparison_box.setObjectName("Card")
        comparison_layout = QVBoxLayout(comparison_box)
        comparison_layout.setContentsMargins(10, 7, 10, 7)
        comparison_title = QLabel(
            "WITHOUT GRIDMIND (MODELED COUNTERFACTUAL) vs. WITH GRIDMIND"
        )
        comparison_title.setProperty("role", "cardTitle")
        comparison_layout.addWidget(comparison_title)
        self.comparison_table = QTableWidget()
        configure_table(
            self.comparison_table,
            ["Metric", "Without GRIDMIND", "With GRIDMIND", "Delta"],
        )
        self.comparison_table.setMinimumHeight(160)
        comparison_layout.addWidget(self.comparison_table)
        layout.addWidget(comparison_box, 2)

        self.reserve_slider.valueChanged.connect(self._on_reserve_changed)
        self.apply_mode_button.clicked.connect(self.apply_microgrid_mode)

    def _on_reserve_changed(self, value: int) -> None:
        self.reserve_label.setText(f"{value}%")

    def apply_microgrid_mode(self) -> None:
        """Apply cloud_connected + offline SoC reserve through the engine."""
        self.engine.set_microgrid_mode(
            MicrogridModeRequest(
                cloud_connected=self.cloud_checkbox.isChecked(),
                offline_soc_reserve_pct=float(self.reserve_slider.value()),
                operator_id="operator-1",
                reason="desktop renewable management screen",
            )
        )

    def set_cloud_connected(self, connected: bool) -> None:
        """Programmatically set the cloud connectivity checkbox."""
        self.cloud_checkbox.setChecked(connected)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh forecast / dispatch plots, comparison panel and mode banner."""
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
            f"Condition: {status.operating_condition} · "
            f"PV {status.pv_dispatched_kw:.1f} kW · "
            f"Wind {status.wind_dispatched_kw:.1f} kW · "
            f"BESS {status.bess_power_kw:+.1f} kW · "
            f"SoC {status.bess_soc_pct:.1f}% · "
            f"MILP {status.milp_solve_ms:.2f} ms"
        )
        if status.cloud_connected:
            self.offline_banner.setText(
                f"CLOUD CONNECTED · online advisory sync active · "
                f"effective SoC floor {status.bess_soc_min_effective_pct:.1f}% · "
                f"pending advisories {status.pending_offline_advisories}"
            )
            self.offline_banner.setStyleSheet(
                f"color: {ACCENT}; border: 1px solid {ACCENT}; "
                "border-radius: 4px; padding: 5px 8px;"
            )
        else:
            self.offline_banner.setText(
                f"LOCAL_EDGE_AUTONOMOUS · zero cloud calls · "
                f"offline SoC reserve {self.reserve_slider.value()}% · "
                f"effective floor {status.bess_soc_min_effective_pct:.1f}% · "
                f"pending WAL advisories {status.pending_offline_advisories}"
            )
            self.offline_banner.setStyleSheet(
                f"color: {WARNING_RANGE_A}; border: 1px solid {WARNING_RANGE_A}; "
                "border-radius: 4px; padding: 5px 8px;"
            )

        # ------------------------- dispatch plot --------------------------- #
        steps = list(schedule.steps)
        plot_item = self.dispatch_plot.getPlotItem()
        plot_item.clear()
        plot_item.addLegend()
        if steps:
            xs = [float(step.step_offset) for step in steps]
            plot_item.plot(
                xs,
                [float(step.pv_forecast_kw) for step in steps],
                pen=pg.mkPen(ENERGIZED_NORMAL, width=2.0),
                name="PV forecast",
            )
            plot_item.plot(
                xs,
                [float(step.wind_forecast_kw) for step in steps],
                pen=pg.mkPen(BACKUP_RESTORED_ALT, width=2.0),
                name="Wind forecast",
            )
            plot_item.plot(
                xs,
                [float(step.load_forecast_kw) for step in steps],
                pen=pg.mkPen(ACCENT, width=2.0),
                name="Load forecast",
            )
            plot_item.plot(
                xs,
                [float(step.bess_power_kw) for step in steps],
                pen=pg.mkPen(WARNING_RANGE_A, width=2.0),
                name="BESS dispatch",
            )

        # --------------------------- SoC plot ------------------------------ #
        soc_item = self.soc_plot.getPlotItem()
        soc_item.clear()
        if steps:
            xs = [float(step.step_offset) for step in steps]
            soc_item.plot(
                xs,
                [float(step.projected_soc_pct) for step in steps],
                pen=pg.mkPen(ENERGIZED_NORMAL, width=2.2),
                name="Projected SoC",
            )
        min_bound = float(status.bess_soc_min_effective_pct)
        max_bound = 90.0
        offline_reserve = float(self.reserve_slider.value())
        soc_item.addItem(
            pg.InfiniteLine(
                pos=min_bound,
                angle=0,
                pen=pg.mkPen(
                    ENERGIZED_NORMAL, width=1.2, style=Qt.PenStyle.DashLine
                ),
            )
        )
        soc_item.addItem(
            pg.InfiniteLine(
                pos=max_bound,
                angle=0,
                pen=pg.mkPen(
                    FAULT_CRITICAL, width=1.2, style=Qt.PenStyle.DashLine
                ),
            )
        )
        soc_item.addItem(
            pg.InfiniteLine(
                pos=offline_reserve,
                angle=0,
                pen=pg.mkPen(
                    WARNING_RANGE_A, width=1.2, style=Qt.PenStyle.DotLine
                ),
            )
        )
        soc_item.setYRange(0.0, 105.0)
        self.soc_plot.setTitle(
            f"BESS SoC Trajectory · min {min_bound:.0f}% / max {max_bound:.0f}% / "
            f"offline reserve {offline_reserve:.0f}%",
            color=TEXT_SECONDARY,
            size="8pt",
        )

        # ----------------------- comparison panel -------------------------- #
        with_peak_import = max(
            (float(step.projected_grid_import_kw) for step in steps), default=0.0
        )
        if with_peak_import <= 0.0 and bundle.history:
            with_peak_import = float(bundle.history[-1].substation_import_kw)
        reduction_pct = (
            float(plan.expected_peak_reduction_pct) if plan is not None else 0.0
        )
        without_peak_import = with_peak_import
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
                without_peak_import = max(net_loads)
        elif reduction_pct > 0.0 and reduction_pct < 99.0:
            without_peak_import = with_peak_import / (1.0 - reduction_pct / 100.0)
        transformer_kva = 0.0
        for node in bundle.topology.nodes:
            if node.asset_type == "TRANSFORMER":
                value = node.inspector_details.get("load_kva")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    transformer_kva = max(transformer_kva, float(value))
        without_transformer_kva = transformer_kva
        if reduction_pct > 0.0 and reduction_pct < 99.0:
            without_transformer_kva = transformer_kva / (
                1.0 - reduction_pct / 100.0
            )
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
        shifted_kwh = 0.0
        if plan is not None:
            for schedule_values in plan.flexible_load_shifted_kw.values():
                shifted_kwh += sum(float(value) for value in schedule_values)
        else:
            shifted_kwh = float(status.flexible_load_shifted_kw)
        rows: list[list[object]] = [
            [
                "Peak import (kW)",
                f"{without_peak_import:.1f}",
                f"{with_peak_import:.1f}",
                f"{with_peak_import - without_peak_import:+.1f}",
            ],
            [
                "Peak transformer loading (kVA)",
                f"{without_transformer_kva:.1f}",
                f"{transformer_kva:.1f}",
                f"{transformer_kva - without_transformer_kva:+.1f}",
            ],
            [
                "ToU energy cost ($)",
                f"{without_cost:.2f}",
                f"{with_cost:.2f}",
                f"{with_cost - without_cost:+.2f}",
            ],
            [
                "ToU savings ($)",
                "0.00",
                f"{savings:.2f}",
                f"{savings:+.2f}",
            ],
            [
                "Flexible load shifted (kWh)",
                "0.0",
                f"{shifted_kwh:.2f}",
                f"{shifted_kwh:+.2f}",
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
