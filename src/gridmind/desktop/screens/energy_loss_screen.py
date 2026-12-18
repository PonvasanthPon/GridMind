"""Energy Loss & NTL (M5) compact audit-only analysis pane."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.plotting import reset_plot
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    CAUTION_BORDER,
    FAULT_CRITICAL,
    OPEN_BREAKER_GREEN,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.desktop.widgets import (
    LegendEntry,
    configure_table,
    format_timestamp,
    make_plot,
    set_table_rows,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge


class EnergyLossScreen(BaseScreen):
    """AT&C vs suspected NTL waterfall, priority cases and field dispatch."""

    TERMINAL_OUTCOMES = (
        "CONFIRMED_THEFT",
        "CONFIRMED_METER_FAULT",
        "CONFIRMED_BILLING_ERROR",
        "CLEARED_NO_ISSUE",
    )

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        self.selected_case_id: str | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.lock_banner = QLabel(
            "Audit-Only: Auto-Disconnect Disabled — NO REMOTE CONSUMER "
            "DISCONNECTION · auto_disconnect=False"
        )
        self.lock_banner.setProperty("role", "warningBanner")
        self.lock_banner.setFont(mono_font(8))
        self.lock_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lock_banner.setWordWrap(True)
        layout.addWidget(self.lock_banner)

        self.summary_label = QLabel("AT&C / NTL: awaiting simulation step")
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(8))
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.summary_label)

        self.waterfall_plot = make_plot(
            title="RDSS Energy-Accounting Waterfall",
            left_label="Energy (kWh)",
            bottom_label="Stage",
            min_height=150,
        )
        layout.addWidget(self.waterfall_plot, 1)

        self.case_table = QTableWidget()
        configure_table(
            self.case_table,
            [
                "Case",
                "Meter",
                "Bus",
                "Zone",
                "Root Cause",
                "Team",
                "Priority",
                "Attributed kWh",
                "Status",
            ],
        )
        self.case_table.setMinimumHeight(105)
        self.case_table.setMaximumHeight(125)
        layout.addWidget(self.case_table)

        action_row = QHBoxLayout()
        action_row.setSpacing(4)
        self.dispatch_button = QPushButton("Dispatch Field Crew")
        self.dispatch_button.setProperty("accent", "true")
        self.close_outcome_combo = QComboBox()
        self.close_outcome_combo.addItems(list(self.TERMINAL_OUTCOMES))
        self.close_button = QPushButton("Close Case")
        self.close_button.setProperty("success", "true")
        action_row.addWidget(self.dispatch_button)
        action_row.addWidget(self.close_outcome_combo)
        action_row.addWidget(self.close_button)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.transcript_view = QPlainTextEdit()
        self.transcript_view.setReadOnly(True)
        self.transcript_view.setMaximumHeight(70)
        layout.addWidget(self.transcript_view, 1)

        self.dispatch_button.clicked.connect(self.dispatch_selected_case)
        self.close_button.clicked.connect(self.close_selected_case)
        self.case_table.itemSelectionChanged.connect(self._on_case_selection)

    def _on_case_selection(self) -> None:
        rows = self.case_table.selectionModel().selectedRows()
        if not rows:
            return
        item = self.case_table.item(rows[0].row(), 0)
        if item is not None:
            self.selected_case_id = item.text()

    def select_case(self, case_id: str) -> bool:
        for row in range(self.case_table.rowCount()):
            item = self.case_table.item(row, 0)
            if item is not None and item.text() == case_id:
                self.case_table.selectRow(row)
                self.selected_case_id = case_id
                return True
        return False

    def dispatch_selected_case(self) -> None:
        if self.selected_case_id is None:
            return
        self.engine.dispatch_ntl_case(
            self.selected_case_id,
            "operator-1",
            "crew-alpha",
            "dispatched from ETAP CAD energy loss pane",
        )

    def close_selected_case(self) -> None:
        if self.selected_case_id is None:
            return
        self.engine.close_ntl_case(
            self.selected_case_id,
            "inspector-1",
            self.close_outcome_combo.currentText(),
            "field inspection closure via ETAP CAD pane",
        )

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        accounting = bundle.accounting
        waterfall = accounting.waterfall
        self.summary_label.setText(
            f"Feeder {accounting.feeder_id or bundle.feeder_id} · "
            f"AT&C {waterfall.atc_loss_pct:.2f}% · Suspected NTL "
            f"{waterfall.suspected_ntl_pct:.2f}% · Supplied "
            f"{waterfall.energy_supplied_kwh:.1f} kWh · Metered "
            f"{waterfall.energy_metered_kwh:.1f} kWh · Residual "
            f"{waterfall.residual_unaccounted_kwh:.2f} kWh · Revenue-at-risk "
            f"${waterfall.estimated_revenue_at_risk_usd:.2f} · "
            f"auto_disconnect={accounting.auto_disconnect}"
        )
        labels = [
            "Supplied",
            "Tech Loss",
            "Metered",
            "Billed",
            "Comm Gap",
            "Meter Drift",
            "Suspected NTL",
            "Residual",
        ]
        values = [
            float(waterfall.energy_supplied_kwh),
            float(waterfall.technical_loss_kwh),
            float(waterfall.energy_metered_kwh),
            float(waterfall.energy_billed_kwh),
            float(waterfall.commercial_billing_gap_kwh),
            float(waterfall.attributed_meter_drift_kwh),
            float(waterfall.attributed_suspected_ntl_kwh),
            float(waterfall.residual_unaccounted_kwh),
        ]
        colors = [
            OPEN_BREAKER_GREEN,
            WARNING_RANGE_A,
            ACCENT,
            "#7C3AED",
            CAUTION_BORDER,
            "#EA580C",
            FAULT_CRITICAL,
            FAULT_CRITICAL,
        ]
        plot_item = self.waterfall_plot.getPlotItem()
        reset_plot(plot_item)
        xs = list(range(len(labels)))
        plot_item.addItem(
            pg.BarGraphItem(
                x=xs, height=values, width=0.62, brushes=colors, pen=None
            )
        )
        plot_item.getAxis("bottom").setTicks(
            [[(index, labels[index]) for index in xs]]
        )
        plot_item.getAxis("bottom").setStyle(tickFont=mono_font(6))
        plot_item.setYRange(0.0, max(1.0, max(values) * 1.12))
        self.waterfall_plot.set_legend(
            [
                LegendEntry("Supplied", OPEN_BREAKER_GREEN),
                LegendEntry("Tech loss", WARNING_RANGE_A),
                LegendEntry("Metered", ACCENT),
                LegendEntry("Audit / NTL", FAULT_CRITICAL),
            ]
        )
        cases = list(bundle.ntl_cases.cases)
        case_ids = [case.case_id for case in cases]
        if self.selected_case_id not in case_ids:
            self.selected_case_id = case_ids[0] if case_ids else None
        case_rows = [
            [
                case.case_id,
                case.meter_id,
                case.bus_id or "—",
                case.dt_zone_id or "—",
                case.root_cause_class.value,
                case.recommended_team.value,
                f"{case.priority_score:.1f}",
                f"{case.attributed_kwh:.2f}",
                case.status.value,
            ]
            for case in cases
        ]
        if not case_rows:
            case_rows = [
                ["—", "—", "—", "—", "NORMAL", "NO_ACTION", "0.0", "0.00", "NO_CASES"]
            ]
        set_table_rows(self.case_table, case_rows)
        self.case_table.resizeColumnsToContents()
        self.case_table.horizontalHeader().setStretchLastSection(True)
        if self.selected_case_id is not None:
            self.select_case(self.selected_case_id)
        self.dispatch_button.setEnabled(
            any(
                case.case_id == self.selected_case_id
                and case.status.value == "OPEN_FOR_INVESTIGATION"
                for case in cases
            )
        )
        self.close_button.setEnabled(
            any(
                case.case_id == self.selected_case_id
                and case.status.value
                in ("OPEN_FOR_INVESTIGATION", "DISPATCHED_TO_FIELD")
                for case in cases
            )
        )
        lines = [
            f"[{format_timestamp(item.timestamp_utc)}] {item.channel_type} "
            f"{item.sender_role}->{','.join(item.recipient_roles)}: {item.message_text} "
            f"[auto_disconnect={item.auto_disconnect}]"
            for item in list(bundle.escalations)[-20:]
        ]
        self.transcript_view.setPlainText(
            "\n".join(lines) if lines else "No NTL field-inspection transcripts yet."
        )
