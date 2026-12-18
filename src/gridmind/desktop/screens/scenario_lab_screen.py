"""Scenario Laboratory compact pane with all 8 disturbance injectors."""

from __future__ import annotations

from typing import Literal, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    FAULT_CRITICAL,
    OPEN_BREAKER_GREEN,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    mono_font,
)
from gridmind.desktop.widgets import (
    configure_table,
    format_timestamp,
    set_table_rows,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import (
    INJECTION_TYPES,
    InjectionType,
    ScenarioInjectionRequest,
    ScenarioInjectionResponse,
)

_INJECTOR_DESCRIPTIONS: dict[str, str] = {
    "TRANSFORMER_OVERLOAD": "1.45x load ramp · M1/M3 relief",
    "TRANSFORMER_DEGRADATION": "Cooling degradation · M1 mode",
    "FEEDER_FAULT": "SLG/LL/3PH fault · M2 FLISR",
    "RENEWABLE_FLUCTUATION": "PV cloud drop/surge · M3/M4",
    "BATTERY_CONSTRAINT": "SoC ceiling + derate · M3 MILP",
    "VOLTAGE_IMBALANCE": "Phase A/B asymmetry · M4 VUF",
    "ENERGY_THEFT_DISCREPANCY": "Meter bypass shortfall · M5 audit",
    "COMMUNICATION_INTERRUPTION": "WAN outage + bias · M3/M4/M5",
}


class ScenarioLabScreen(BaseScreen):
    """Grid of eight disturbance injectors + active/response summary."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        self.last_injection_response: ScenarioInjectionResponse | None = None
        self._current_health = 100.0
        self._current_alert_count = 0
        self._current_directive_count = 0
        self.injector_buttons: dict[str, QPushButton] = {}
        self.injector_cards: dict[str, QFrame] = {}
        self.injector_titles: dict[str, QLabel] = {}
        self.injector_severity: dict[str, QDoubleSpinBox] = {}
        self.injector_targets: dict[str, QLineEdit] = {}
        self.injector_fault_types: dict[str, QComboBox] = {}
        self.injector_renewable_modes: dict[str, QComboBox] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(4)
        self.boundary_label = QLabel(
            "Reversible · requires_operator_approval=True · auto_disconnect=False · "
            "REAL-TIME SIMULATED TELEMETRY"
        )
        self.boundary_label.setProperty("role", "mono")
        self.boundary_label.setFont(mono_font(7))
        self.boundary_label.setStyleSheet(f"color: {ACCENT};")
        self.boundary_label.setWordWrap(True)
        outer.addWidget(self.boundary_label)

        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setMinimumHeight(120)
        self.cards_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        grid = QGridLayout()
        grid.setSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        for index, injection_type in enumerate(INJECTION_TYPES):
            card = self._build_injector_card(injection_type)
            grid.addWidget(card, index // 2, index % 2)
        layout.addLayout(grid)
        layout.addStretch(1)
        self.cards_scroll.setWidget(host)
        outer.addWidget(self.cards_scroll, 1)

        self.response_label = QLabel(
            "No injection applied yet — choose an injector card above."
        )
        self.response_label.setWordWrap(True)
        self.response_label.setFont(mono_font(7))
        self.response_label.setFixedHeight(52)
        self.response_label.setStyleSheet(
            "background-color: #FFFFFF; border: 1px solid #CBD5E1; padding: 3px;"
        )
        outer.addWidget(self.response_label)

        self.before_after_table = QTableWidget()
        configure_table(
            self.before_after_table,
            ["Metric", "Before", "After", "Delta"],
        )
        self.before_after_table.setFixedHeight(138)
        self.before_after_table.setWordWrap(False)
        self.before_after_table.verticalHeader().setDefaultSectionSize(21)
        comparison_header = self.before_after_table.horizontalHeader()
        comparison_header.setStretchLastSection(False)
        comparison_header.setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        for column, width in ((1, 95), (2, 95), (3, 85)):
            comparison_header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Fixed
            )
            self.before_after_table.setColumnWidth(column, width)
        outer.addWidget(self.before_after_table)

        self.active_table = QTableWidget()
        configure_table(
            self.active_table,
            ["Type", "Target", "Severity", "Step", "Modules", "Notes"],
        )
        self.active_table.setFixedHeight(58)
        self.active_table.verticalHeader().setDefaultSectionSize(21)
        outer.addWidget(self.active_table)
        self.engine.injection_applied.connect(self._on_injection_applied)

    def _build_injector_card(self, injection_type: InjectionType) -> QFrame:
        key = str(injection_type)
        card = QFrame()
        card.setObjectName("ScenarioCard")
        card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        card.setMinimumWidth(150)
        box_layout = QVBoxLayout(card)
        box_layout.setContentsMargins(8, 8, 8, 8)
        box_layout.setSpacing(4)

        title = QLabel(key.replace("_", " ").upper())
        title.setWordWrap(True)
        title.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: 8.5pt; font-weight: 700; "
            "background: transparent;"
        )
        box_layout.addWidget(title)
        self.injector_titles[key] = title

        desc = QLabel(_INJECTOR_DESCRIPTIONS.get(key, ""))
        desc.setProperty("role", "subtitle")
        desc.setWordWrap(True)
        desc.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 7pt; background: transparent;"
        )
        box_layout.addWidget(desc)

        # Row 1 — severity / multiplier + subtype selector when applicable.
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(4)
        severity = QDoubleSpinBox()
        severity.setRange(0.1, 3.0)
        severity.setSingleStep(0.1)
        severity.setDecimals(1)
        severity.setValue(1.0)
        severity.setFixedWidth(58)
        severity.setToolTip("Severity / multiplier")
        controls.addWidget(severity)
        self.injector_severity[key] = severity
        if injection_type == "FEEDER_FAULT":
            fault_combo = QComboBox()
            fault_combo.addItems(["SLG", "LL", "THREE_PHASE"])
            fault_combo.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            controls.addWidget(fault_combo, 1)
            self.injector_fault_types[key] = fault_combo
        elif injection_type == "RENEWABLE_FLUCTUATION":
            mode_combo = QComboBox()
            mode_combo.addItems(["CLOUD_DROP", "SURGE"])
            mode_combo.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            controls.addWidget(mode_combo, 1)
            self.injector_renewable_modes[key] = mode_combo
        else:
            controls.addStretch(1)
        box_layout.addLayout(controls)

        # Row 2 — full-width target line edit.
        target = QLineEdit()
        target.setPlaceholderText("target (optional)")
        target.setClearButtonEnabled(True)
        target.setMinimumWidth(120)
        target.setFixedHeight(26)
        target.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        box_layout.addWidget(target)
        self.injector_targets[key] = target

        # Row 3 — full-width industrial action button.
        button = QPushButton("Inject Disturbance")
        button.setProperty("inject", "true")
        button.setObjectName(f"inject_{key}")
        button.setMinimumHeight(30)
        button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        button.clicked.connect(
            lambda _checked=False, itype=key: self.inject(itype)
        )
        box_layout.addWidget(button)
        self.injector_buttons[key] = button
        self.injector_cards[key] = card
        return card

    def inject(self, injection_type: str) -> None:
        if injection_type not in self.injector_severity:
            return
        severity = float(self.injector_severity[injection_type].value())
        target = self.injector_targets[injection_type].text().strip() or None
        fault_type: Literal["SLG", "LL", "THREE_PHASE"] = "SLG"
        if injection_type in self.injector_fault_types:
            selected_fault = self.injector_fault_types[injection_type].currentText()
            fault_type = (
                "SLG"
                if selected_fault == "SLG"
                else "LL"
                if selected_fault == "LL"
                else "THREE_PHASE"
            )
        renewable_mode: Literal["CLOUD_DROP", "SURGE"] = "CLOUD_DROP"
        if injection_type in self.injector_renewable_modes:
            selected_mode = self.injector_renewable_modes[
                injection_type
            ].currentText()
            renewable_mode = "SURGE" if selected_mode == "SURGE" else "CLOUD_DROP"
        typed_injection = cast(InjectionType, injection_type)
        self.engine.inject_scenario(
            ScenarioInjectionRequest(
                injection_type=typed_injection,
                target_asset=target,
                severity=severity,
                fault_type=fault_type,
                renewable_mode=renewable_mode,
                notes=f"ETAP CAD Scenario Lab: {injection_type}",
            )
        )

    @staticmethod
    def _comparison_item(
        text: str,
        *,
        right: bool = False,
        color: str | None = None,
    ) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setFont(mono_font(7))
        alignment = Qt.AlignmentFlag.AlignVCenter
        if right:
            alignment |= Qt.AlignmentFlag.AlignRight
        else:
            alignment |= Qt.AlignmentFlag.AlignLeft
        item.setTextAlignment(alignment)
        if color is not None:
            item.setForeground(QColor(color))
        return item

    def _populate_comparison(
        self,
        rows: list[tuple[str, str, str, str, bool]],
    ) -> None:
        table = self.before_after_table
        table.setRowCount(0)
        table.setRowCount(len(rows))
        for row_index, (metric, before, after, delta, positive) in enumerate(rows):
            delta_color = (
                OPEN_BREAKER_GREEN if positive else FAULT_CRITICAL
            )
            table.setItem(
                row_index, 0, self._comparison_item(metric, right=False)
            )
            table.setItem(
                row_index, 1, self._comparison_item(before, right=True)
            )
            table.setItem(
                row_index, 2, self._comparison_item(after, right=True)
            )
            table.setItem(
                row_index,
                3,
                self._comparison_item(delta, right=True, color=delta_color),
            )
            table.setRowHeight(row_index, 21)

    def _on_injection_applied(self, response: object) -> None:
        if not isinstance(response, ScenarioInjectionResponse):
            return
        self.last_injection_response = response
        self.response_label.setText(
            f"{response.injection_type} executed at step {response.step} · "
            f"responding modules: {', '.join(response.responding_modules) or 'none'} · "
            f"requires_operator_approval={response.requires_operator_approval} · "
            f"auto_disconnect={response.auto_disconnect}"
        )
        before_injections = (
            len(self.last_bundle.simulation.active_injections)
            if self.last_bundle is not None
            else 0
        )
        health_before = float(self._current_health)
        health_after = float(response.updated_health_score)
        health_delta = health_after - health_before
        modules_after = len(response.responding_modules)
        injections_after = len(response.active_injections)
        injection_delta = injections_after - before_injections
        alerts_before = int(self._current_alert_count)
        alerts_after = alerts_before + int(response.new_alert_count)
        alerts_delta = alerts_after - alerts_before
        directives_before = int(self._current_directive_count)
        directives_after = len(response.responding_directives)
        directive_delta = directives_after - directives_before
        rows: list[tuple[str, str, str, str, bool]] = [
            (
                "Health score",
                f"{health_before:.2f}",
                f"{health_after:.2f}",
                f"{health_delta:+.2f}",
                health_delta >= 0.0,
            ),
            (
                "Modules",
                "0",
                str(modules_after),
                f"{modules_after:+d}",
                modules_after > 0,
            ),
            (
                "Active inject.",
                str(before_injections),
                str(injections_after),
                f"{injection_delta:+d}",
                injection_delta <= 0,
            ),
            (
                "New alerts",
                str(alerts_before),
                str(alerts_after),
                f"{alerts_delta:+d}",
                alerts_delta <= 0,
            ),
            (
                "Directives",
                str(directives_before),
                str(directives_after),
                f"{directive_delta:+d}",
                directives_after > 0,
            ),
        ]
        self._populate_comparison(rows)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        self._current_health = float(bundle.unified.platform_health_score)
        self._current_alert_count = len(bundle.alerts)
        self._current_directive_count = len(bundle.directives)
        rows = [
            [
                record.injection_type,
                record.target_asset or "auto",
                f"{record.severity:.2f}",
                record.started_step,
                ", ".join(record.responding_modules) or "pending",
                f"{format_timestamp(record.applied_at_utc)} · {record.notes}",
            ]
            for record in bundle.simulation.active_injections
        ]
        if not rows:
            rows = [["NONE", "—", "—", "—", "—", "No active disturbances"]]
        set_table_rows(self.active_table, rows)
        for row_index in range(self.active_table.rowCount()):
            self.active_table.setRowHeight(row_index, 21)
        self.active_table.resizeColumnsToContents()
        self.active_table.horizontalHeader().setStretchLastSection(True)
