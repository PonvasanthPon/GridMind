"""Screen 8 — Scenario Laboratory with all 8 bounded disturbance injectors."""

from __future__ import annotations

from typing import Literal, cast

from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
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
from gridmind.desktop.theme import ACCENT, mono_font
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
    "TRANSFORMER_OVERLOAD": "1.45x load multiplier ramp · M1/M3 thermal relief",
    "TRANSFORMER_DEGRADATION": "Cooling efficiency degradation · M1 fault mode",
    "FEEDER_FAULT": "OpenDSS SLG/LL/3PH fault · M2 FLISR (operator approval)",
    "RENEWABLE_FLUCTUATION": "PV cloud drop or surge · M3/M4 voltage guard",
    "BATTERY_CONSTRAINT": "Tightened SoC ceiling + inverter derate · M3 MILP",
    "VOLTAGE_IMBALANCE": "Phase A/B load asymmetry · M4 NEMA VUF",
    "ENERGY_THEFT_DISCREPANCY": "Meter bypass shortfall · M5 audit only",
    "COMMUNICATION_INTERRUPTION": "WAN outage + sensor bias · M3/M4/M5 offline",
}


class ScenarioLabScreen(BaseScreen):
    """Grid of eight disturbance injectors + active injections + before/after."""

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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel("Scenario Laboratory — 8 Bounded Disturbance Injectors")
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.boundary_label = QLabel(
            "Reversible · requires_operator_approval=True · auto_disconnect=False · "
            "REAL-TIME SIMULATED TELEMETRY"
        )
        self.boundary_label.setProperty("role", "mono")
        self.boundary_label.setFont(mono_font(8))
        self.boundary_label.setStyleSheet(f"color: {ACCENT};")
        header.addWidget(self.boundary_label)
        layout.addLayout(header)

        # ------------------------ injector grid ---------------------------- #
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for index, injection_type in enumerate(INJECTION_TYPES):
            card = self._build_injector_card(injection_type)
            grid.addWidget(card, index // 2, index % 2)
        scroll.setWidget(grid_host)
        layout.addWidget(scroll, 3)

        # --------------------- response summary row ------------------------ #
        summary_row = QHBoxLayout()
        summary_row.setSpacing(8)
        response_frame = QFrame()
        response_frame.setObjectName("Card")
        response_layout = QVBoxLayout(response_frame)
        response_layout.setContentsMargins(10, 6, 10, 6)
        response_title = QLabel("BEFORE / AFTER RESPONDING-MODULE SUMMARY")
        response_title.setProperty("role", "cardTitle")
        response_layout.addWidget(response_title)
        self.response_label = QLabel(
            "No injection applied yet — choose an injector card above."
        )
        self.response_label.setWordWrap(True)
        self.response_label.setFont(mono_font(8))
        response_layout.addWidget(self.response_label)
        summary_row.addWidget(response_frame, 3)

        self.before_after_table = QTableWidget()
        configure_table(
            self.before_after_table,
            ["Metric", "Before", "After"],
        )
        self.before_after_table.setMaximumHeight(150)
        summary_row.addWidget(self.before_after_table, 2)
        layout.addLayout(summary_row, 1)

        # --------------------- active injections table --------------------- #
        active_frame = QFrame()
        active_frame.setObjectName("Card")
        active_layout = QVBoxLayout(active_frame)
        active_layout.setContentsMargins(8, 6, 8, 6)
        active_title = QLabel("ACTIVE INJECTIONS")
        active_title.setProperty("role", "cardTitle")
        active_layout.addWidget(active_title)
        self.active_table = QTableWidget()
        configure_table(
            self.active_table,
            [
                "Injection Type",
                "Target Asset",
                "Severity",
                "Started Step",
                "Responding Modules",
                "Applied At",
                "Notes",
            ],
        )
        self.active_table.setMaximumHeight(130)
        active_layout.addWidget(self.active_table)
        layout.addWidget(active_frame, 1)

        self.engine.injection_applied.connect(self._on_injection_applied)

    def _build_injector_card(self, injection_type: InjectionType) -> QGroupBox:
        box = QGroupBox(injection_type.replace("_", " "))
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(10, 8, 10, 8)
        box_layout.setSpacing(4)
        desc = QLabel(_INJECTOR_DESCRIPTIONS.get(str(injection_type), ""))
        desc.setProperty("role", "subtitle")
        desc.setWordWrap(True)
        box_layout.addWidget(desc)
        controls = QHBoxLayout()
        controls.setSpacing(4)
        controls.addWidget(QLabel("Severity:"))
        severity = QDoubleSpinBox()
        severity.setRange(0.1, 3.0)
        severity.setSingleStep(0.1)
        severity.setDecimals(1)
        severity.setValue(1.0)
        controls.addWidget(severity)
        self.injector_severity[str(injection_type)] = severity
        target = QLineEdit()
        target.setPlaceholderText("optional target (bus/asset/meter)")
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

    # ----------------------------- injection ------------------------------- #
    def inject(self, injection_type: str) -> None:
        """Inject one disturbance using the card's current controls."""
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
                notes=f"Scenario Laboratory: {injection_type}",
            )
        )

    def _on_injection_applied(self, response: object) -> None:
        if not isinstance(response, ScenarioInjectionResponse):
            return
        self.last_injection_response = response
        details = " · ".join(
            f"{key}={value}"
            for key, value in list(response.details.items())[:6]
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
            [
                "Responding modules",
                "—",
                ", ".join(response.responding_modules) or "none",
            ],
            [
                "Active injections",
                str(before_injections),
                str(len(response.active_injections)),
            ],
            ["New alerts", "0", str(response.new_alert_count)],
            [
                "Responding directives",
                "—",
                ", ".join(response.responding_directives) or "none",
            ],
        ]
        set_table_rows(self.before_after_table, rows)
        self.before_after_table.resizeColumnsToContents()
        self.before_after_table.horizontalHeader().setStretchLastSection(True)

    # ----------------------------- update ---------------------------------- #
    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh active injections and remember latest health baseline."""
        self.last_bundle = bundle
        self._current_health = float(bundle.unified.platform_health_score)
        rows: list[list[object]] = [
            [
                record.injection_type,
                record.target_asset or "auto",
                f"{record.severity:.2f}",
                record.started_step,
                ", ".join(record.responding_modules) or "pending",
                format_timestamp(record.applied_at_utc),
                record.notes,
            ]
            for record in bundle.simulation.active_injections
        ]
        if not rows:
            rows = [
                [
                    "NONE",
                    "—",
                    "—",
                    "—",
                    "—",
                    "--:--:--",
                    "No active disturbances",
                ]
            ]
        set_table_rows(self.active_table, rows)
        self.active_table.resizeColumnsToContents()
        self.active_table.horizontalHeader().setStretchLastSection(True)
        self.active_table.setProperty("active_count", len(bundle.simulation.active_injections))
