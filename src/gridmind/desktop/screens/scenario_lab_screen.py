"""Scenario Laboratory compact pane with all 8 disturbance injectors."""

from __future__ import annotations

from typing import Literal, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import ACCENT, TEXT_SECONDARY, mono_font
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
    "TRANSFORMER_OVERLOAD": "1.45x load ramp · M1/M3 thermal relief",
    "TRANSFORMER_DEGRADATION": "Cooling degradation · M1 fault mode",
    "FEEDER_FAULT": "SLG/LL/3PH fault · M2 FLISR approval",
    "RENEWABLE_FLUCTUATION": "PV cloud drop/surge · M3/M4 voltage guard",
    "BATTERY_CONSTRAINT": "SoC ceiling + inverter derate · M3 MILP",
    "VOLTAGE_IMBALANCE": "Phase A/B asymmetry · M4 NEMA VUF",
    "ENERGY_THEFT_DISCREPANCY": "Meter bypass shortfall · M5 audit only",
    "COMMUNICATION_INTERRUPTION": "WAN outage + bias · M3/M4/M5 offline",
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
        self.injector_buttons: dict[str, QPushButton] = {}
        self.injector_severity: dict[str, QDoubleSpinBox] = {}
        self.injector_targets: dict[str, QLineEdit] = {}
        self.injector_fault_types: dict[str, QComboBox] = {}
        self.injector_renewable_modes: dict[str, QComboBox] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)
        self.boundary_label = QLabel(
            "Reversible · requires_operator_approval=True · auto_disconnect=False · "
            "REAL-TIME SIMULATED TELEMETRY"
        )
        self.boundary_label.setProperty("role", "mono")
        self.boundary_label.setFont(mono_font(7))
        self.boundary_label.setStyleSheet(f"color: {ACCENT};")
        self.boundary_label.setWordWrap(True)
        layout.addWidget(self.boundary_label)

        grid = QGridLayout()
        grid.setSpacing(5)
        for index, injection_type in enumerate(INJECTION_TYPES):
            grid.addWidget(
                self._build_injector_card(injection_type), index // 2, index % 2
            )
        layout.addLayout(grid)

        self.response_label = QLabel(
            "No injection applied yet — choose an injector card above."
        )
        self.response_label.setWordWrap(True)
        self.response_label.setFont(mono_font(7))
        self.response_label.setStyleSheet(
            "background-color: #FFFFFF; border: 1px solid #C5CEDB; padding: 4px;"
        )
        layout.addWidget(self.response_label)

        self.before_after_table = QTableWidget()
        configure_table(self.before_after_table, ["Metric", "Before", "After"])
        self.before_after_table.setMinimumHeight(100)
        self.before_after_table.setMaximumHeight(120)
        layout.addWidget(self.before_after_table)

        self.active_table = QTableWidget()
        configure_table(
            self.active_table,
            ["Type", "Target", "Severity", "Step", "Modules", "Notes"],
        )
        self.active_table.setMinimumHeight(70)
        self.active_table.setMaximumHeight(90)
        layout.addWidget(self.active_table)
        scroll.setWidget(host)
        outer.addWidget(scroll)
        self.engine.injection_applied.connect(self._on_injection_applied)

    def _build_injector_card(self, injection_type: InjectionType) -> QGroupBox:
        box = QGroupBox(injection_type.replace("_", " "))
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(6, 5, 6, 5)
        box_layout.setSpacing(3)
        desc = QLabel(_INJECTOR_DESCRIPTIONS.get(str(injection_type), ""))
        desc.setProperty("role", "subtitle")
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 7pt;")
        box_layout.addWidget(desc)
        controls = QHBoxLayout()
        controls.setSpacing(3)
        severity = QDoubleSpinBox()
        severity.setRange(0.1, 3.0)
        severity.setSingleStep(0.1)
        severity.setDecimals(1)
        severity.setValue(1.0)
        severity.setMaximumWidth(55)
        controls.addWidget(severity)
        self.injector_severity[str(injection_type)] = severity
        target = QLineEdit()
        target.setPlaceholderText("target (optional)")
        target.setClearButtonEnabled(True)
        controls.addWidget(target, 1)
        self.injector_targets[str(injection_type)] = target
        if injection_type == "FEEDER_FAULT":
            fault_combo = QComboBox()
            fault_combo.addItems(["SLG", "LL", "THREE_PHASE"])
            controls.addWidget(fault_combo)
            self.injector_fault_types[str(injection_type)] = fault_combo
        if injection_type == "RENEWABLE_FLUCTUATION":
            mode_combo = QComboBox()
            mode_combo.addItems(["CLOUD_DROP", "SURGE"])
            controls.addWidget(mode_combo)
            self.injector_renewable_modes[str(injection_type)] = mode_combo
        box_layout.addLayout(controls)
        button = QPushButton("Inject Disturbance")
        button.setProperty("accent", "true")
        button.setObjectName(f"inject_{injection_type}")
        button.clicked.connect(
            lambda _checked=False, itype=str(injection_type): self.inject(itype)
        )
        box_layout.addWidget(button)
        self.injector_buttons[str(injection_type)] = button
        return box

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
            selected_mode = self.injector_renewable_modes[injection_type].currentText()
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

    def _on_injection_applied(self, response: object) -> None:
        if not isinstance(response, ScenarioInjectionResponse):
            return
        self.last_injection_response = response
        details = " · ".join(
            f"{key}={value}" for key, value in list(response.details.items())[:5]
        )
        self.response_label.setText(
            f"Injection {response.injection_type} executed at step {response.step} — "
            f"responding modules: {', '.join(response.responding_modules) or 'none'} · "
            f"new alerts: {response.new_alert_count} · "
            f"directives: {', '.join(response.responding_directives) or 'none'} · "
            f"health after: {response.updated_health_score:.2f} · "
            f"requires_operator_approval={response.requires_operator_approval} · "
            f"auto_disconnect={response.auto_disconnect} · {details}"
        )
        before_injections = (
            len(self.last_bundle.simulation.active_injections)
            if self.last_bundle is not None
            else 0
        )
        rows: list[list[object]] = [
            [
                "Platform health score",
                f"{self._current_health:.2f}",
                f"{response.updated_health_score:.2f}",
            ],
            ["Responding modules", "—", ", ".join(response.responding_modules) or "none"],
            ["Active injections", str(before_injections), str(len(response.active_injections))],
            ["New alerts", "0", str(response.new_alert_count)],
            ["Directives", "—", ", ".join(response.responding_directives) or "none"],
        ]
        set_table_rows(self.before_after_table, rows)
        self.before_after_table.resizeColumnsToContents()
        self.before_after_table.horizontalHeader().setStretchLastSection(True)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        self._current_health = float(bundle.unified.platform_health_score)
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
        self.active_table.resizeColumnsToContents()
        self.active_table.horizontalHeader().setStretchLastSection(True)
