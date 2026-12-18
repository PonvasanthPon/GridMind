"""Screen 9 — Native OS Engineering Report Exports (CSV/JSON/PDF/PNG)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import TEXT_SECONDARY, mono_font
from gridmind.desktop.worker import (
    DesktopStateBundle,
    ExportedReport,
    SimulationEngineBridge,
)
from gridmind.schemas import REPORT_FORMATS, REPORT_SCOPES, ReportFormat, ReportScope

_SCOPE_LABELS: dict[ReportScope, str] = {
    "unified": "Unified Executive Platform",
    "m1_transformer": "M1 — Transformer Thermal Intelligence",
    "m2_fault_flisr": "M2 — Fault Detection & FLISR",
    "m3_microgrid": "M3 — Renewable Microgrid EMS",
    "m4_state_estimation": "M4 — Grid State Estimation",
    "m5_ntl_accounting": "M5 — Energy Accounting & NTL",
}


class ReportsScreen(BaseScreen):
    """Scope selector, native QFileDialog export buttons, preview and log."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        self.last_exported: ExportedReport | None = None
        self.export_buttons: dict[str, QPushButton] = {}
        self._scope_keys: tuple[ReportScope, ...] = REPORT_SCOPES

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel(
            "Reports — Multi-Format Engineering Report Exports (CSV / JSON / PDF / PNG)"
        )
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.export_status_label = QLabel("No report exported in this session")
        self.export_status_label.setProperty("role", "mono")
        self.export_status_label.setFont(mono_font(9))
        self.export_status_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        header.addWidget(self.export_status_label)
        layout.addLayout(header)

        controls_frame = QFrame()
        controls_frame.setObjectName("Card")
        controls_layout = QHBoxLayout(controls_frame)
        controls_layout.setContentsMargins(10, 8, 10, 8)
        controls_layout.addWidget(QLabel("Report Scope:"))
        self.scope_combo = QComboBox()
        self.scope_combo.setMinimumWidth(260)
        for scope in self._scope_keys:
            self.scope_combo.addItem(_SCOPE_LABELS[scope], scope)
        controls_layout.addWidget(self.scope_combo)
        controls_layout.addStretch(1)
        for fmt in REPORT_FORMATS:
            button = QPushButton(f"Export {fmt.upper()}…")
            button.setProperty("accent", "true" if fmt in ("pdf", "json") else "false")
            button.clicked.connect(
                lambda _checked=False, fmt_key=str(fmt): self.export_with_dialog(fmt_key)
            )
            self.export_buttons[str(fmt)] = button
            controls_layout.addWidget(button)
        layout.addWidget(controls_frame)

        preview_frame = QFrame()
        preview_frame.setObjectName("Card")
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(10, 8, 10, 8)
        preview_title = QLabel("LIVE INLINE REPORT PREVIEW SUMMARY")
        preview_title.setProperty("role", "cardTitle")
        preview_layout.addWidget(preview_title)
        self.preview_text = QPlainTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setMinimumHeight(240)
        preview_layout.addWidget(self.preview_text)
        layout.addWidget(preview_frame, 2)

        log_frame = QFrame()
        log_frame.setObjectName("Card")
        log_layout = QVBoxLayout(log_frame)
        log_layout.setContentsMargins(10, 8, 10, 8)
        log_title = QLabel("QUICK-EXPORT STATUS LOG")
        log_title.setProperty("role", "cardTitle")
        log_layout.addWidget(log_title)
        self.status_log = QPlainTextEdit()
        self.status_log.setReadOnly(True)
        self.status_log.setMaximumHeight(150)
        log_layout.addWidget(self.status_log)
        layout.addWidget(log_frame, 1)

        self.scope_combo.currentIndexChanged.connect(self._refresh_preview)
        self.engine.report_exported.connect(self._on_report_exported)

    # ----------------------------- export API ------------------------------ #
    def current_scope(self) -> ReportScope:
        index = self.scope_combo.currentIndex()
        if 0 <= index < len(self._scope_keys):
            return self._scope_keys[index]
        return "unified"

    def export_to_path(
        self, scope: ReportScope, fmt: ReportFormat, dest_path: str | Path
    ) -> None:
        """Export a report directly to ``dest_path`` (no dialog, testable)."""
        self.engine.export_report(scope, fmt, str(dest_path))

    def export_with_dialog(self, fmt_key: str) -> None:
        """Open the native OS save dialog and export the selected scope."""
        fmt: ReportFormat = "csv"
        if fmt_key == "json":
            fmt = "json"
        elif fmt_key == "pdf":
            fmt = "pdf"
        elif fmt_key == "png":
            fmt = "png"
        scope = self.current_scope()
        filters = {
            "csv": "CSV files (*.csv)",
            "json": "JSON files (*.json)",
            "pdf": "PDF documents (*.pdf)",
            "png": "PNG images (*.png)",
        }
        default_path = Path.home() / f"gridmind_{scope}.{fmt}"
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            f"Export {scope} report ({fmt.upper()})",
            str(default_path),
            filters[fmt],
        )
        if filename:
            if not filename.lower().endswith(f".{fmt}"):
                filename = f"{filename}.{fmt}"
            self.export_to_path(scope, fmt, filename)

    def _on_report_exported(self, event: object) -> None:
        if not isinstance(event, ExportedReport):
            return
        self.last_exported = event
        self.export_status_label.setText(
            f"Exported {event.filename} · {event.byte_size} bytes · "
            f"SHA-256 {event.sha256_hex[:12]}…"
        )
        existing = self.status_log.toPlainText().strip()
        line = (
            f"{event.fmt.upper()} | scope={event.scope} | {event.filename} | "
            f"{event.byte_size} bytes | sha256={event.sha256_hex[:16]} | "
            f"path={event.dest_path} | telemetry=REAL_TIME_SIMULATED_TELEMETRY"
        )
        self.status_log.setPlainText(f"{existing}\n{line}".strip())

    # ----------------------------- preview --------------------------------- #
    def _refresh_preview(self, index: int | None = None) -> None:
        del index
        bundle = self.last_bundle
        if bundle is None:
            self.preview_text.setPlainText(
                "Awaiting engine state — run the simulation to preview report metrics."
            )
            return
        scope = self.current_scope()
        unified = bundle.unified
        module_scores = " · ".join(
            f"{module}={self._as_float(summary.get('module_score', 0.0)):.2f}"
            for module, summary in (
                (module, unified.module_summaries.get(module, {}))
                for module in ("M1", "M2", "M3", "M4", "M5")
            )
        )
        lines = [
            "GRIDMIND v4.0.0 Desktop Engineering Report Preview",
            f"Scope: {scope} ({_SCOPE_LABELS[scope]})",
            f"Feeder: {bundle.feeder_id} | Scenario: {bundle.scenario_id} | "
            f"Sim step: {bundle.simulation.current_step}/{bundle.simulation.total_steps}",
            f"Platform health: {unified.platform_health_score:.2f} ({unified.platform_status})",
            "Telemetry source: REAL_TIME_SIMULATED_TELEMETRY",
            "integration_mode: GENERIC_OPEN_API_EMULATION | proprietary_sdk_used: False",
            "auto_disconnect: False | FLISR requires_operator_approval: True",
            f"Module scores: {module_scores}",
            f"Alerts recorded: {len(bundle.alerts)} | "
            f"Cross-module directives: {len(bundle.directives)} | "
            f"Timeline steps: {len(bundle.history)}",
            "",
        ]
        if scope == "unified":
            lines.extend(
                [
                    f"Monitored transformers: {bundle.topology.monitored_transformers}",
                    f"Active anomalies: {bundle.topology.active_anomalies}",
                    f"Network loading: {bundle.topology.current_network_loading_pct:.1f}%",
                    f"Renewable generation: {bundle.topology.renewable_generation_kw:.1f} kW",
                    f"BESS SoC: {bundle.topology.bess_soc_pct:.1f}%",
                    f"AT&C / suspected NTL: {bundle.topology.atc_loss_pct:.2f}% / "
                    f"{bundle.topology.suspected_ntl_pct:.2f}%",
                ]
            )
        elif scope == "m1_transformer":
            fleet = bundle.fleet
            if fleet is not None:
                lines.extend(
                    [
                        f"Fleet assets: {fleet.total_assets}",
                        f"Fleet min / mean health: {fleet.fleet_min_health_index:.2f} / "
                        f"{fleet.fleet_mean_health_index:.2f}",
                        f"Assets at risk: {fleet.assets_at_risk_count}",
                    ]
                )
                for risk in list(fleet.assets)[:5]:
                    lines.append(
                        f"  {risk.asset_id}: health {risk.health_index:.1f}, "
                        f"hot-spot {risk.hot_spot_c:.1f} °C, loading "
                        f"{risk.load_factor_k * 100.0:.1f}%, mode {risk.fault_mode.value}"
                    )
            else:
                lines.append("No transformer fleet snapshot recorded yet.")
        elif scope == "m2_fault_flisr":
            incidents = bundle.flisr_incidents
            lines.append(f"FLISR incidents: {len(incidents)}")
            for incident in list(incidents)[-5:]:
                plan = incident.plan
                lines.append(
                    f"  {incident.incident_id[:8]}: {incident.status.value} · "
                    f"{plan.fault_type.value} @ {plan.suspected_section or '—'} · "
                    f"restored {plan.restored_kw:.1f} kW · "
                    f"requires_operator_approval={plan.requires_operator_approval}"
                )
        elif scope == "m3_microgrid":
            status = bundle.microgrid_status
            schedule = bundle.microgrid_schedule
            lines.extend(
                [
                    f"Operating condition: {status.operating_condition}",
                    f"Cloud connected: {status.cloud_connected} | offline autonomy: "
                    f"{status.offline_autonomy_active}",
                    f"PV / Wind / BESS: {status.pv_dispatched_kw:.1f} / "
                    f"{status.wind_dispatched_kw:.1f} / {status.bess_power_kw:+.1f} kW",
                    f"BESS SoC: {status.bess_soc_pct:.1f}% | effective floor "
                    f"{status.bess_soc_min_effective_pct:.1f}% | "
                    f"EFC {status.bess_efc_cumulative:.4f}",
                    f"ToU savings: ${status.cumulative_savings_usd:.2f} | curtailment "
                    f"{status.total_curtailment_kwh:.2f} kWh | MILP {status.milp_solve_ms:.2f} ms",
                    f"Schedule horizon: {schedule.horizon_steps} steps · "
                    f"solver={schedule.solver_status}",
                ]
            )
        elif scope == "m4_state_estimation":
            grid = bundle.grid_state
            rmse = (
                float(grid.wls_metrics.rmse_pu)
                if grid.wls_metrics.rmse_pu is not None
                else 0.0
            )
            lines.extend(
                [
                    f"Direct observability: "
                    f"{grid.observability_summary.direct_observability_pct:.1f}% "
                    f"({grid.observability_summary.direct_sensor_buses} direct / "
                    f"{grid.observability_summary.pseudo_estimated_buses} pseudo)",
                    f"WLS converged={grid.wls_metrics.converged} · "
                    f"RMSE={rmse:.5f} p.u. · "
                    f"max_lnr={grid.wls_metrics.max_lnr:.2f} · "
                    f"chi_square_passed={grid.wls_metrics.chi_square_passed}",
                    f"Anomaly: {grid.anomaly_classification.mode} "
                    f"({grid.anomaly_classification.confidence * 100.0:.1f}%)",
                    f"Voltage range: {grid.voltage_summary.v_min_pu:.3f}-"
                    f"{grid.voltage_summary.v_max_pu:.3f} p.u. · violations "
                    f"{grid.voltage_summary.total_voltage_violations}",
                    f"Reverse power-flow branches: {len(grid.reverse_power_flow_branches)}",
                ]
            )
        else:
            accounting = bundle.accounting
            waterfall = accounting.waterfall
            summary = bundle.ntl_cases.summary
            lines.extend(
                [
                    f"AT&C loss: {waterfall.atc_loss_pct:.2f}% | suspected NTL: "
                    f"{waterfall.suspected_ntl_pct:.2f}%",
                    f"Supplied {waterfall.energy_supplied_kwh:.2f} kWh · metered "
                    f"{waterfall.energy_metered_kwh:.2f} kWh · residual "
                    f"{waterfall.residual_unaccounted_kwh:.2f} kWh",
                    f"Attributed suspected NTL: {waterfall.attributed_suspected_ntl_kwh:.2f} kWh · "
                    f"revenue-at-risk ${waterfall.estimated_revenue_at_risk_usd:.2f}",
                    f"DT zones: {len(accounting.dt_zones)} · NTL cases: "
                    f"{summary.total_cases} (open {summary.open_cases}, "
                    f"dispatched {summary.dispatched_cases}, closed {summary.closed_cases})",
                    f"AUTO-DISCONNECT: DISABLED (AUDIT ONLY) · "
                    f"auto_disconnect={accounting.auto_disconnect}",
                ]
            )
        lines.extend(
            [
                "",
                "Available formats: CSV (metric rows), JSON (full payload), "
                "PDF 1.4 (pure-Python writer), PNG (1200x700 Pillow chart).",
                "Use the Export buttons above to invoke the native OS save dialog.",
            ]
        )
        self.preview_text.setPlainText("\n".join(lines))

    @staticmethod
    def _as_float(value: object) -> float:
        if isinstance(value, bool):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        return 0.0

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh the live inline report preview summary."""
        self.last_bundle = bundle
        self._refresh_preview()
