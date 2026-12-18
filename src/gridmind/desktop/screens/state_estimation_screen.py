"""Grid State Estimation (M4) compact analysis pane."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.plotting import plot_three_phase_profile
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import TEXT_SECONDARY, mono_font
from gridmind.desktop.widgets import configure_table, make_plot, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.edge_runtime.ecrio_adapter import (
    TopologyAuditRequest,
    TopologyAuditResponse,
)


class StateEstimationScreen(BaseScreen):
    """3-phase WLS voltage profile, observability table and read-only audits."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        self.last_audit_response: TopologyAuditResponse | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.summary_label = QLabel("WLS: awaiting simulation step")
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(7))
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.summary_label)

        audit_row = QHBoxLayout()
        audit_row.setSpacing(4)
        self.live_audit_button = QPushButton("Live Check")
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
        layout.addLayout(audit_row)

        self.audit_result_label = QLabel(
            "Read-only WLS + 7th ONNX audit: select Live Check, Sensor Bias "
            "(+0.10 p.u.) or Switch Mismatch."
        )
        self.audit_result_label.setProperty("role", "mono")
        self.audit_result_label.setFont(mono_font(7))
        self.audit_result_label.setWordWrap(True)
        layout.addWidget(self.audit_result_label)

        self.voltage_plot = make_plot(
            title="Three-Phase Bus Voltage Profile (p.u.)",
            left_label="Voltage (p.u.)",
            bottom_label="Bus ID",
            legend=True,
            min_height=165,
            rotate_bottom_ticks=-35.0,
        )
        layout.addWidget(self.voltage_plot, 1)

        self.observability_table = QTableWidget()
        configure_table(
            self.observability_table,
            [
                "Bus",
                "Tier",
                "V p.u.",
                "Sigma p.u.",
                "VUF %",
                "ANSI",
                "Reverse Flow",
            ],
        )
        self.observability_table.setMinimumHeight(135)
        layout.addWidget(self.observability_table, 1)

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

    def run_audit(self, mode: str) -> None:
        if mode == "LIVE_CHECK":
            request = TopologyAuditRequest(mode="LIVE_CHECK")
        elif mode == "INJECT_SENSOR_BIAS":
            request = TopologyAuditRequest(mode="INJECT_SENSOR_BIAS", bias_pu=0.10)
        else:
            request = TopologyAuditRequest(mode="INJECT_SWITCH_MISMATCH")
        self.engine.run_topology_audit(request)

    def _on_audit_result(self, response: object) -> None:
        if not isinstance(response, TopologyAuditResponse):
            return
        self.last_audit_response = response
        self.audit_result_label.setText(
            f"{response.audit_mode} · anomaly={response.anomaly_mode} "
            f"({response.anomaly_confidence * 100.0:.1f}%) · "
            f"chi2_pass={response.chi_square_passed} · max_lnr={response.max_lnr:.2f} · "
            f"topology_consistent={response.topology_consistent} · "
            f"target_bus={response.target_bus or '—'} · "
            f"target_switch={response.target_switch or '—'} · "
            f"{response.recommended_action}"
        )

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        grid = bundle.grid_state
        observability = bundle.observability
        wls = grid.wls_metrics
        voltage_summary = grid.voltage_summary
        obs = grid.observability_summary
        self.summary_label.setText(
            f"WLS converged={wls.converged} · {wls.solve_time_ms:.2f} ms · "
            f"RMSE={wls.rmse_pu if wls.rmse_pu is not None else 0.0:.5f} p.u. · "
            f"direct observability={obs.direct_observability_pct:.1f}% · "
            f"max_lnr={wls.max_lnr:.2f} · chi2_pass={wls.chi_square_passed} · "
            f"anomaly={grid.anomaly_classification.mode} · "
            f"V {voltage_summary.v_min_pu:.3f}-{voltage_summary.v_max_pu:.3f} p.u."
        )
        buses = sorted(observability.buses, key=lambda item: item.bus_id)
        reverse_buses: set[str] = set()
        for branch in grid.reverse_power_flow_branches:
            reverse_buses.add(str(branch.from_bus).lower())
            reverse_buses.add(str(branch.to_bus).lower())
        plot_three_phase_profile(
            self.voltage_plot.getPlotItem(),
            buses,
            title="Three-Phase Bus Voltage Profile (p.u.)",
            y_min=0.88,
            y_max=1.12,
        )
        rows: list[list[object]] = []
        for bus in buses:
            values = list(bus.estimated_v_pu.values())
            mean_v = sum(values) / len(values) if values else 0.0
            rows.append(
                [
                    bus.bus_id,
                    bus.observability_tier,
                    f"{mean_v:.4f}",
                    f"{bus.posterior_sigma_pu:.5f}",
                    f"{bus.vuf_pct:.3f}",
                    bus.ansi_status,
                    "YES" if bus.bus_id.lower() in reverse_buses else "NO",
                ]
            )
        if not rows:
            rows = [["—", "PSEUDO_ESTIMATED", "1.0000", "0.00000", "0.000", "NORMAL", "NO"]]
        set_table_rows(self.observability_table, rows)
        self.observability_table.resizeColumnsToContents()
        self.observability_table.horizontalHeader().setStretchLastSection(True)
