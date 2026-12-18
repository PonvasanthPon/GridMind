"""Screen 7 — Module 5 Energy Intelligence & NTL Audit Workbench."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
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
    configure_table,
    format_timestamp,
    make_plot,
    set_table_rows,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge


class EnergyLossScreen(BaseScreen):
    """AT&C vs suspected NTL KPIs, RDSS waterfall, zone table and case queue."""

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
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel(
            "Energy Intelligence — Module 5 RDSS Energy Accounting & NTL Audit"
        )
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.summary_label = QLabel("Energy accounting: awaiting simulation step")
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(9))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        header.addWidget(self.summary_label)
        layout.addLayout(header)

        self.lock_banner = QLabel(
            "AUTO-DISCONNECT: DISABLED (AUDIT ONLY) — NO REMOTE CONSUMER "
            "DISCONNECTION EXISTS · auto_disconnect=False · referral & field "
            "inspection workflow only"
        )
        self.lock_banner.setProperty("role", "warningBanner")
        self.lock_banner.setFont(mono_font(9))
        self.lock_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lock_banner)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        self.atc_card = KpiCard(
            "AT&C Loss",
            unit="%",
            subtitle="Billing x collection efficiency",
        )
        self.ntl_card = KpiCard(
            "Suspected NTL",
            unit="%",
            subtitle="Physics-separated theft residual",
        )
        self.revenue_card = KpiCard(
            "Revenue at Risk", unit="USD", subtitle="Estimated tariff exposure"
        )
        self.residual_card = KpiCard(
            "Residual Unaccounted",
            unit="kWh",
            subtitle="Supplied - metered - technical",
        )
        for card in (
            self.atc_card,
            self.ntl_card,
            self.revenue_card,
            self.residual_card,
        ):
            kpi_row.addWidget(card)
        layout.addLayout(kpi_row)

        waterfall_frame = QFrame()
        waterfall_frame.setObjectName("Card")
        waterfall_layout = QVBoxLayout(waterfall_frame)
        waterfall_layout.setContentsMargins(8, 6, 8, 6)
        waterfall_title = QLabel("RDSS ENERGY-ACCOUNTING WATERFALL")
        waterfall_title.setProperty("role", "cardTitle")
        waterfall_layout.addWidget(waterfall_title)
        self.waterfall_plot = make_plot(
            left_label="Energy (kWh)",
            bottom_label="RDSS energy-accounting stage",
            min_height=190,
        )
        waterfall_layout.addWidget(self.waterfall_plot)
        layout.addWidget(waterfall_frame, 2)

        tables_row = QHBoxLayout()
        tables_row.setSpacing(8)
        zone_frame = QFrame()
        zone_frame.setObjectName("Card")
        zone_layout = QVBoxLayout(zone_frame)
        zone_layout.setContentsMargins(8, 6, 8, 6)
        zone_title = QLabel("DT / LATERAL-ZONE ENERGY BALANCE (clickable)")
        zone_title.setProperty("role", "cardTitle")
        zone_layout.addWidget(zone_title)
        self.zone_table = QTableWidget()
        configure_table(
            self.zone_table,
            [
                "Zone",
                "Transformer",
                "Meters",
                "Supplied kWh",
                "Tech Loss kWh",
                "Metered kWh",
                "Residual kWh",
                "Suspected NTL kWh",
                "NTL %",
                "Revenue at Risk $",
            ],
        )
        self.zone_table.setMinimumHeight(130)
        zone_layout.addWidget(self.zone_table)
        self.zone_detail_label = QLabel("Select a DT zone row for accounting detail.")
        self.zone_detail_label.setProperty("role", "mono")
        self.zone_detail_label.setFont(mono_font(8))
        self.zone_detail_label.setWordWrap(True)
        zone_layout.addWidget(self.zone_detail_label)
        tables_row.addWidget(zone_frame, 2)

        case_frame = QFrame()
        case_frame.setObjectName("Card")
        case_layout = QVBoxLayout(case_frame)
        case_layout.setContentsMargins(8, 6, 8, 6)
        case_title = QLabel("PRIORITIZED INVESTIGATION QUEUE (AUDIT ONLY)")
        case_title.setProperty("role", "cardTitle")
        case_layout.addWidget(case_title)
        self.case_table = QTableWidget()
        configure_table(
            self.case_table,
            [
                "Case",
                "Meter",
                "Bus",
                "Zone",
                "Root Cause",
                "Recommended Team",
                "Priority",
                "Attributed kWh",
                "Revenue Risk $",
                "Status",
            ],
        )
        self.case_table.setMinimumHeight(130)
        case_layout.addWidget(self.case_table)
        action_row = QHBoxLayout()
        self.dispatch_button = QPushButton("Dispatch Field Crew")
        self.dispatch_button.setProperty("accent", "true")
        self.close_outcome_combo = QComboBox()
        self.close_outcome_combo.addItems(list(self.TERMINAL_OUTCOMES))
        self.close_button = QPushButton("Close Case")
        self.close_button.setProperty("success", "true")
        action_row.addWidget(self.dispatch_button)
        action_row.addWidget(self.close_outcome_combo)
        action_row.addWidget(self.close_button)
        case_layout.addLayout(action_row)
        tables_row.addWidget(case_frame, 3)
        layout.addLayout(tables_row, 2)

        transcript_frame = QFrame()
        transcript_frame.setObjectName("Card")
        transcript_layout = QVBoxLayout(transcript_frame)
        transcript_layout.setContentsMargins(8, 6, 8, 6)
        transcript_title = QLabel("ECRIO MCPTT_PTT FIELD-INSPECTION TRANSCRIPT LOG")
        transcript_title.setProperty("role", "cardTitle")
        transcript_layout.addWidget(transcript_title)
        self.transcript_view = QPlainTextEdit()
        self.transcript_view.setReadOnly(True)
        self.transcript_view.setMaximumHeight(110)
        transcript_layout.addWidget(self.transcript_view)
        layout.addWidget(transcript_frame)

        self.dispatch_button.clicked.connect(self.dispatch_selected_case)
        self.close_button.clicked.connect(self.close_selected_case)
        self.case_table.itemSelectionChanged.connect(self._on_case_selection)
        self.zone_table.cellClicked.connect(self._on_zone_clicked)

    # ----------------------------- case actions ---------------------------- #
    def _on_case_selection(self) -> None:
        rows = self.case_table.selectionModel().selectedRows()
        if not rows:
            return
        item = self.case_table.item(rows[0].row(), 0)
        if item is not None:
            self.selected_case_id = item.text()

    def select_case(self, case_id: str) -> bool:
        """Select one NTL case row by case_id and remember it."""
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
            "dispatched from desktop energy intelligence screen",
        )

    def close_selected_case(self) -> None:
        if self.selected_case_id is None:
            return
        self.engine.close_ntl_case(
            self.selected_case_id,
            "inspector-1",
            self.close_outcome_combo.currentText(),
            "field inspection closure via desktop workstation",
        )

    def _on_zone_clicked(self, row: int, column: int) -> None:
        del column
        if self.last_bundle is None:
            return
        zones = self.last_bundle.accounting.dt_zones
        if 0 <= row < len(zones):
            zone = zones[row]
            self.zone_detail_label.setText(
                f"Zone {zone.zone_id} (transformer {zone.upstream_transformer_id or '—'}) · "
                f"buses {', '.join(zone.bus_ids[:8]) or '—'} · "
                f"meters {zone.meter_count} · supplied {zone.energy_supplied_kwh:.2f} kWh · "
                f"technical {zone.technical_loss_kwh:.2f} kWh · "
                f"metered {zone.energy_metered_kwh:.2f} kWh · "
                f"residual {zone.residual_unaccounted_kwh:.2f} kWh · "
                f"suspected NTL {zone.attributed_suspected_ntl_kwh:.2f} kWh "
                f"({zone.suspected_ntl_pct:.2f}%) · revenue-at-risk "
                f"${zone.estimated_revenue_at_risk_usd:.2f} · "
                f"auto_disconnect={zone.auto_disconnect}"
            )

    # ----------------------------- update ---------------------------------- #
    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh KPI cards, RDSS waterfall, zone table, cases and transcript."""
        self.last_bundle = bundle
        accounting = bundle.accounting
        waterfall = accounting.waterfall
        self.summary_label.setText(
            f"Feeder {accounting.feeder_id or bundle.feeder_id} · "
            f"step {accounting.step} · billing eff {waterfall.billing_efficiency_pct:.2f}% · "
            f"collection eff {waterfall.collection_efficiency_pct:.2f}% · "
            f"T&D loss {waterfall.td_loss_pct:.2f}% · "
            f"auto_disconnect={accounting.auto_disconnect} · "
            f"proprietary_sdk_used={accounting.proprietary_sdk_used}"
        )
        self.atc_card.set_value(
            f"{waterfall.atc_loss_pct:.2f}",
            subtitle="AT&C loss %",
            color=WARNING_RANGE_A if waterfall.atc_loss_pct > 5.0 else ENERGIZED_NORMAL,
        )
        self.ntl_card.set_value(
            f"{waterfall.suspected_ntl_pct:.2f}",
            subtitle="Suspected NTL %",
            color=FAULT_CRITICAL if waterfall.suspected_ntl_pct > 2.0 else WARNING_RANGE_A,
        )
        self.revenue_card.set_value(
            f"{waterfall.estimated_revenue_at_risk_usd:.2f}",
            subtitle="Estimated exposure",
            color=WARNING_RANGE_A,
        )
        self.residual_card.set_value(
            f"{waterfall.residual_unaccounted_kwh:.2f}",
            subtitle=f"Attributed NTL {waterfall.attributed_suspected_ntl_kwh:.2f} kWh",
            color=ACCENT,
        )

        # RDSS waterfall chart.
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
            ENERGIZED_NORMAL,
            WARNING_RANGE_A,
            ACCENT,
            "#7C4DFF",
            WARNING_RANGE_A,
            "#FF8A3D",
            FAULT_CRITICAL,
            FAULT_CRITICAL,
        ]
        plot_item = self.waterfall_plot.getPlotItem()
        plot_item.clear()
        xs = list(range(len(labels)))
        plot_item.addItem(
            pg.BarGraphItem(
                x=xs,
                height=values,
                width=0.62,
                brushes=colors,
                pen=None,
            )
        )
        plot_item.getAxis("bottom").setTicks(
            [[(index, labels[index]) for index in xs]]
        )
        plot_item.getAxis("bottom").setStyle(tickFont=mono_font(7))
        plot_item.setYRange(0.0, max(1.0, max(values) * 1.15))

        # DT / lateral-zone table.
        zone_rows: list[list[object]] = [
            [
                zone.zone_id,
                zone.upstream_transformer_id or "—",
                zone.meter_count,
                f"{zone.energy_supplied_kwh:.2f}",
                f"{zone.technical_loss_kwh:.2f}",
                f"{zone.energy_metered_kwh:.2f}",
                f"{zone.residual_unaccounted_kwh:.2f}",
                f"{zone.attributed_suspected_ntl_kwh:.2f}",
                f"{zone.suspected_ntl_pct:.2f}",
                f"{zone.estimated_revenue_at_risk_usd:.2f}",
            ]
            for zone in accounting.dt_zones
        ]
        if not zone_rows:
            zone_rows = [
                ["—", "—", 0, "0.00", "0.00", "0.00", "0.00", "0.00", "0.00", "0.00"]
            ]
        set_table_rows(self.zone_table, zone_rows)
        self.zone_table.resizeColumnsToContents()
        self.zone_table.horizontalHeader().setStretchLastSection(True)

        # NTL investigation queue.
        cases = list(bundle.ntl_cases.cases)
        case_ids = [case.case_id for case in cases]
        if self.selected_case_id not in case_ids:
            self.selected_case_id = case_ids[0] if case_ids else None
        case_rows: list[list[object]] = [
            [
                case.case_id,
                case.meter_id,
                case.bus_id or "—",
                case.dt_zone_id or "—",
                case.root_cause_class.value,
                case.recommended_team.value,
                f"{case.priority_score:.1f}",
                f"{case.attributed_kwh:.2f}",
                f"{case.estimated_revenue_at_risk_usd:.2f}",
                case.status.value,
            ]
            for case in cases
        ]
        if not case_rows:
            case_rows = [
                [
                    "—",
                    "—",
                    "—",
                    "—",
                    "NORMAL",
                    "NO_ACTION",
                    "0.0",
                    "0.00",
                    "0.00",
                    "NO_CASES",
                ]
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

        # MCPTT transcript log.
        lines = [
            f"[{format_timestamp(item.timestamp_utc)}] {item.channel_type} "
            f"{item.sender_role} -> {','.join(item.recipient_roles)} "
            f"({item.talkgroup_id}): {item.message_text} "
            f"[auto_disconnect={item.auto_disconnect}, {item.delivery_status}]"
            for item in list(bundle.escalations)[-40:]
        ]
        self.transcript_view.setPlainText(
            "\n".join(lines)
            if lines
            else "No field-inspection MCPTT transcripts yet."
        )
