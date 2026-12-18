"""Reports compact analysis pane for native CSV/JSON/PDF/PNG exports."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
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
    """Scope selector, native OS export buttons, preview and export log."""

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
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)

        self.export_status_label = QLabel("No report exported in this session")
        self.export_status_label.setProperty("role", "mono")
        self.export_status_label.setFont(mono_font(8))
        self.export_status_label.setWordWrap(True)
        self.export_status_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.export_status_label)

        controls = QHBoxLayout()
        controls.setSpacing(4)
        controls.addWidget(QLabel("Scope:"))
        self.scope_combo = QComboBox()
        for scope in self._scope_keys:
            self.scope_combo.addItem(_SCOPE_LABELS[scope], scope)
        controls.addWidget(self.scope_combo, 1)
        layout.addLayout(controls)

        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        for fmt in REPORT_FORMATS:
            button = QPushButton(f"Export {fmt.upper()}…")
            button.setProperty("accent", "true" if fmt in ("pdf", "json") else "false")
            button.clicked.connect(
                lambda _checked=False, fmt_key=str(fmt): self.export_with_dialog(fmt_key)
            )
            self.export_buttons[str(fmt)] = button
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.preview_text = QPlainTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setMinimumHeight(180)
        layout.addWidget(self.preview_text, 2)
        self.status_log = QPlainTextEdit()
        self.status_log.setReadOnly(True)
        self.status_log.setMaximumHeight(80)
        layout.addWidget(self.status_log, 1)

        self.scope_combo.currentIndexChanged.connect(self._refresh_preview)
        self.engine.report_exported.connect(self._on_report_exported)

    def current_scope(self) -> ReportScope:
        index = self.scope_combo.currentIndex()
        if 0 <= index < len(self._scope_keys):
            return self._scope_keys[index]
        return "unified"

    def export_to_path(
        self, scope: ReportScope, fmt: ReportFormat, dest_path: str | Path
    ) -> None:
        self.engine.export_report(scope, fmt, str(dest_path))

    def export_with_dialog(self, fmt_key: str) -> None:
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

    @staticmethod
    def _as_float(value: object) -> float:
        if isinstance(value, bool):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        return 0.0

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
            "GRIDMIND v6.0.0 ETAP CAD Desktop Engineering Report Preview",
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
        elif scope == "m2_fault_flisr":
            lines.append(f"FLISR incidents: {len(bundle.flisr_incidents)}")
        elif scope == "m3_microgrid":
            status = bundle.microgrid_status
            lines.extend(
                [
                    f"Operating condition: {status.operating_condition}",
                    f"Cloud connected: {status.cloud_connected} | offline autonomy: "
                    f"{status.offline_autonomy_active}",
                    f"PV / Wind / BESS: {status.pv_dispatched_kw:.1f} / "
                    f"{status.wind_dispatched_kw:.1f} / {status.bess_power_kw:+.1f} kW",
                    f"BESS SoC: {status.bess_soc_pct:.1f}% | EFC "
                    f"{status.bess_efc_cumulative:.4f} | savings "
                    f"${status.cumulative_savings_usd:.2f}",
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
                    f"{grid.observability_summary.direct_observability_pct:.1f}%",
                    f"WLS converged={grid.wls_metrics.converged} · RMSE={rmse:.5f} p.u. · "
                    f"max_lnr={grid.wls_metrics.max_lnr:.2f}",
                    f"Anomaly: {grid.anomaly_classification.mode}",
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
                    f"Residual unaccounted: {waterfall.residual_unaccounted_kwh:.2f} kWh · "
                    f"revenue-at-risk ${waterfall.estimated_revenue_at_risk_usd:.2f}",
                    f"NTL cases: {summary.total_cases} (open {summary.open_cases}, "
                    f"dispatched {summary.dispatched_cases}, closed {summary.closed_cases})",
                    f"Audit-Only: Auto-Disconnect Disabled · "
                    f"auto_disconnect={accounting.auto_disconnect}",
                ]
            )
        lines.extend(
            [
                "",
                "Formats: CSV, JSON, PDF 1.4 (pure-Python), PNG 1200x700.",
            ]
        )
        self.preview_text.setPlainText("\n".join(lines))

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        self._refresh_preview()
