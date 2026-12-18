"""Screen 6 — Module 4 Grid State Estimation & Observability."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    BG_CANVAS,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.desktop.widgets import configure_table, make_plot, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.edge_runtime.ecrio_adapter import TopologyAuditRequest, TopologyAuditResponse

Array = np.ndarray[Any, Any]


class StateEstimationScreen(BaseScreen):
    """3-phase WLS voltage profile, heatmap, observability table and audits."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        self.last_audit_response: TopologyAuditResponse | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel(
            "Grid State Estimation — Module 4 Multi-Source WLS & Topology Audit"
        )
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.summary_label = QLabel("WLS: awaiting simulation step")
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(8))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        header.addWidget(self.summary_label)
        layout.addLayout(header)

        audit_frame = QFrame()
        audit_frame.setObjectName("Card")
        audit_layout = QVBoxLayout(audit_frame)
        audit_layout.setContentsMargins(10, 6, 10, 6)
        audit_row = QHBoxLayout()
        audit_row.addWidget(QLabel("Read-only topology / bad-data audits:"))
        self.live_audit_button = QPushButton("Live Check Audit")
        self.sensor_bias_audit_button = QPushButton("Sensor Bias Audit")
        self.switch_mismatch_audit_button = QPushButton("Switch Mismatch Audit")
        for button in (
            self.live_audit_button,
            self.sensor_bias_audit_button,
            self.switch_mismatch_audit_button,
        ):
            button.setProperty("accent", "true")
            audit_row.addWidget(button)
        audit_row.addStretch(1)
        audit_layout.addLayout(audit_row)
        self.audit_result_label = QLabel(
            "No audit run yet — select Live Check, Sensor Bias (+0.10 p.u.) or "
            "Switch Mismatch (isolated read-only WLS + 7th ONNX audit)."
        )
        self.audit_result_label.setProperty("role", "mono")
        self.audit_result_label.setFont(mono_font(8))
        self.audit_result_label.setWordWrap(True)
        audit_layout.addWidget(self.audit_result_label)
        layout.addWidget(audit_frame)

        plots_row = QHBoxLayout()
        plots_row.setSpacing(8)
        self.voltage_plot = make_plot(
            title="3-Phase Bus Voltage Profile (Va / Vb / Vc)",
            left_label="Voltage (p.u.)",
            bottom_label="Bus index",
            legend=True,
            min_height=220,
        )
        plots_row.addWidget(self.voltage_plot, 3)

        self.heatmap_plot = pg.PlotWidget(background=BG_CANVAS)
        self.heatmap_plot.setMinimumHeight(220)
        self.heatmap_plot.setMenuEnabled(False)
        self.heatmap_plot.hideButtons()
        heat_item = self.heatmap_plot.getPlotItem()
        heat_item.showGrid(x=False, y=False)
        heat_item.setTitle(
            "Color-Coded Bus Voltage Heatmap (Va / Vb / Vc)",
            color=TEXT_SECONDARY,
            size="9pt",
        )
        heat_item.setLabel("left", "Phase", color=TEXT_SECONDARY)
        heat_item.setLabel("bottom", "Bus index", color=TEXT_SECONDARY)
        self.heatmap_image = pg.ImageItem()
        heat_item.addItem(self.heatmap_image)
        self.color_map = pg.ColorMap(
            [0.0, 0.5, 1.0],
            [
                (0, 230, 118, 255),
                (255, 179, 0, 255),
                (255, 61, 87, 255),
            ],
        )
        self.color_bar = pg.ColorBarItem(
            values=(0.90, 1.10), colorMap=self.color_map
        )
        self.color_bar.setImageItem(self.heatmap_image, insert_in=heat_item)
        self._voltage_lut: Array = self._build_voltage_lut()
        self.heatmap_image.setLookupTable(self._voltage_lut)
        self.heatmap_image.setLevels((0.90, 1.10))
        plots_row.addWidget(self.heatmap_plot, 2)
        layout.addLayout(plots_row, 3)

        table_frame = QFrame()
        table_frame.setObjectName("Card")
        table_layout = QVBoxLayout(table_frame)
        table_layout.setContentsMargins(8, 6, 8, 6)
        table_title = QLabel(
            "Observability, Posterior Uncertainty & Reverse Power Flow"
        )
        table_title.setProperty("role", "cardTitle")
        table_layout.addWidget(table_title)
        self.observability_table = QTableWidget()
        configure_table(
            self.observability_table,
            [
                "Bus",
                "Tier",
                "Sensor Source",
                "V p.u.",
                "Sigma p.u.",
                "VUF %",
                "ANSI Status",
                "Reverse Flow",
            ],
        )
        self.observability_table.setMinimumHeight(150)
        table_layout.addWidget(self.observability_table)
        layout.addWidget(table_frame, 2)

        self.live_audit_button.clicked.connect(
            lambda: self.run_audit("LIVE_CHECK")
        )
        self.sensor_bias_audit_button.clicked.connect(
            lambda: self.run_audit("INJECT_SENSOR_BIAS")
        )
        self.switch_mismatch_audit_button.clicked.connect(
            lambda: self.run_audit("INJECT_SWITCH_MISMATCH")
        )
        self.engine.audit_ready.connect(self._on_audit_result)

    @staticmethod
    def _build_voltage_lut() -> Array:
        lut = np.zeros((256, 4), dtype=np.uint8)
        for index in range(256):
            fraction = index / 255.0
            if fraction < 0.5:
                local = fraction / 0.5
                red = int(0 + (255 - 0) * local)
                green = int(230 + (179 - 230) * local)
                blue = int(118 + (0 - 118) * local)
            else:
                local = (fraction - 0.5) / 0.5
                red = int(255 + (255 - 255) * local)
                green = int(179 + (61 - 179) * local)
                blue = int(0 + (87 - 0) * local)
            lut[index, 0] = red
            lut[index, 1] = green
            lut[index, 2] = blue
            lut[index, 3] = 255
        return lut

    def run_audit(
        self,
        mode: str,
    ) -> None:
        """Run one isolated read-only audit mode through the engine bridge."""
        if mode == "LIVE_CHECK":
            request = TopologyAuditRequest(mode="LIVE_CHECK")
        elif mode == "INJECT_SENSOR_BIAS":
            request = TopologyAuditRequest(
                mode="INJECT_SENSOR_BIAS", bias_pu=0.10
            )
        else:
            request = TopologyAuditRequest(mode="INJECT_SWITCH_MISMATCH")
        self.engine.run_topology_audit(request)

    def _on_audit_result(self, response: object) -> None:
        if not isinstance(response, TopologyAuditResponse):
            return
        self.last_audit_response = response
        bad_data = ", ".join(
            f"{item.bus_id}:{item.sensor_source}:LNR={item.normalized_residual:.2f}"
            for item in response.bad_data_candidates[:5]
        )
        topology_candidates = ", ".join(
            f"{item.switch_id}:{item.assumed_state}->{item.inferred_state}"
            for item in response.topology_candidates[:5]
        )
        self.audit_result_label.setText(
            f"{response.audit_mode} · anomaly_mode={response.anomaly_mode} "
            f"(confidence {response.anomaly_confidence * 100.0:.1f}%) · "
            f"chi_square_passed={response.chi_square_passed} "
            f"(J={response.chi_square_j:.3f}) · max_lnr={response.max_lnr:.2f} · "
            f"topology_consistent={response.topology_consistent} · "
            f"target_bus={response.target_bus or '—'} · "
            f"target_switch={response.target_switch or '—'} · "
            f"bad_data_candidates=[{bad_data or 'none'}] · "
            f"topology_candidates=[{topology_candidates or 'none'}] · "
            f"recommended_action={response.recommended_action}"
        )

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh WLS summary, voltage profile, heatmap and observability table."""
        self.last_bundle = bundle
        grid = bundle.grid_state
        observability = bundle.observability
        wls = grid.wls_metrics
        voltage_summary = grid.voltage_summary
        obs_summary = grid.observability_summary
        self.summary_label.setText(
            f"WLS converged={wls.converged} · {wls.solve_time_ms:.2f} ms · "
            f"RMSE={wls.rmse_pu if wls.rmse_pu is not None else 0.0:.5f} p.u. · "
            f"observability={obs_summary.direct_observability_pct:.1f}% · "
            f"max_lnr={wls.max_lnr:.2f} · chi2_pass={wls.chi_square_passed} · "
            f"anomaly={grid.anomaly_classification.mode} "
            f"({grid.anomaly_classification.confidence * 100.0:.1f}%) · "
            f"Vmin={voltage_summary.v_min_pu:.3f} @ {voltage_summary.v_min_bus or '—'} · "
            f"Vmax={voltage_summary.v_max_pu:.3f} @ {voltage_summary.v_max_bus or '—'} · "
            f"violations={voltage_summary.total_voltage_violations}"
        )

        buses = sorted(observability.buses, key=lambda item: item.bus_id)
        reverse_buses: set[str] = set()
        for branch in grid.reverse_power_flow_branches:
            reverse_buses.add(str(branch.from_bus).lower())
            reverse_buses.add(str(branch.to_bus).lower())

        # --------------------- 3-phase voltage profile --------------------- #
        plot_item = self.voltage_plot.getPlotItem()
        plot_item.clear()
        plot_item.addLegend()
        if buses:
            xs = [float(index) for index in range(len(buses))]
            phase_series: dict[str, list[float]] = {
                "A": [],
                "B": [],
                "C": [],
            }
            for bus in buses:
                for phase in ("A", "B", "C"):
                    value = bus.estimated_v_pu.get(phase)
                    phase_series[phase].append(
                        float(value) if value is not None else math.nan
                    )
            phase_colors = {
                "A": ENERGIZED_NORMAL,
                "B": WARNING_RANGE_A,
                "C": ACCENT,
            }
            for phase in ("A", "B", "C"):
                plot_item.plot(
                    xs,
                    phase_series[phase],
                    pen=pg.mkPen(phase_colors[phase], width=1.8),
                    name=f"V{phase.lower()}",
                )
        for bound, color in ((0.95, ENERGIZED_NORMAL), (1.05, FAULT_CRITICAL)):
            plot_item.addItem(
                pg.InfiniteLine(
                    pos=bound,
                    angle=0,
                    pen=pg.mkPen(
                        color, width=1.1, style=Qt.PenStyle.DashLine
                    ),
                )
            )
        plot_item.setYRange(0.88, 1.12)

        # ------------------------- voltage heatmap ------------------------- #
        if buses:
            heat_data = np.full((3, len(buses)), np.nan, dtype=np.float64)
            for column, bus in enumerate(buses):
                for row, phase in enumerate(("A", "B", "C")):
                    value = bus.estimated_v_pu.get(phase)
                    if value is not None:
                        heat_data[row, column] = float(value)
            self.heatmap_image.setImage(heat_data)
            self.heatmap_image.setRect(QRectF(0.0, 0.0, float(len(buses)), 3.0))
            heat_item = self.heatmap_plot.getPlotItem()
            heat_item.getAxis("left").setTicks(
                [[(0.5, "A"), (1.5, "B"), (2.5, "C")]]
            )
            heat_item.setXRange(0.0, float(len(buses)))
            heat_item.setYRange(0.0, 3.0)
            self._heatmap_shape = (3, len(buses))
        else:
            self._heatmap_shape = (3, 0)

        # ---------------------- observability table ------------------------ #
        rows: list[list[object]] = []
        for bus in buses:
            values = list(bus.estimated_v_pu.values())
            mean_v = sum(values) / len(values) if values else 0.0
            rows.append(
                [
                    bus.bus_id,
                    bus.observability_tier,
                    bus.sensor_source,
                    f"{mean_v:.4f}",
                    f"{bus.posterior_sigma_pu:.5f}",
                    f"{bus.vuf_pct:.3f}",
                    bus.ansi_status,
                    "YES" if bus.bus_id.lower() in reverse_buses else "NO",
                ]
            )
        if not rows:
            rows = [
                [
                    "—",
                    "PSEUDO_ESTIMATED",
                    "PSEUDO_MEASUREMENT",
                    "1.0000",
                    "0.00000",
                    "0.000",
                    "NORMAL",
                    "NO",
                ]
            ]
        set_table_rows(self.observability_table, rows)
        self.observability_table.resizeColumnsToContents()
        self.observability_table.horizontalHeader().setStretchLastSection(True)
