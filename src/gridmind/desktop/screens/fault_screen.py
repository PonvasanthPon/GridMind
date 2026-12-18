"""FLISR / Short-Circuit (M2) compact workbench pane."""

from __future__ import annotations

from typing import Literal

from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import ACCENT, FAULT_CRITICAL, mono_font
from gridmind.desktop.widgets import configure_table, format_timestamp, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import FlisrIncidentRecord, ScenarioInjectionRequest


class FaultScreen(BaseScreen):
    """Quick fault injector, candidate tie audit, approval workflow + MCPTT log."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        self._incidents: list[FlisrIncidentRecord] = []
        self._known_incident_ids: set[str] = set()
        self.selected_incident_id: str | None = None
        self._bus_ids: list[str] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.safety_banner = QLabel(
            "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE · "
            "requires_operator_approval=True"
        )
        self.safety_banner.setProperty("role", "warningBanner")
        self.safety_banner.setFont(mono_font(7))
        self.safety_banner.setWordWrap(True)
        layout.addWidget(self.safety_banner)

        injector_row = QHBoxLayout()
        injector_row.setSpacing(4)
        injector_row.addWidget(QLabel("Bus:"))
        self.fault_bus_combo = QComboBox()
        self.fault_bus_combo.setMinimumWidth(72)
        injector_row.addWidget(self.fault_bus_combo)
        injector_row.addWidget(QLabel("Type:"))
        self.fault_type_combo = QComboBox()
        self.fault_type_combo.addItems(["SLG", "LL", "THREE_PHASE"])
        injector_row.addWidget(self.fault_type_combo)
        injector_row.addWidget(QLabel("R(Ω):"))
        self.fault_resistance_spin = QDoubleSpinBox()
        self.fault_resistance_spin.setDecimals(3)
        self.fault_resistance_spin.setRange(0.01, 1.0)
        self.fault_resistance_spin.setSingleStep(0.01)
        self.fault_resistance_spin.setValue(0.01)
        self.fault_resistance_spin.setEnabled(False)
        self.fault_resistance_spin.setToolTip(
            "Bounded injector models OpenDSS fault resistance r_ohm=0.01 Ω"
        )
        injector_row.addWidget(self.fault_resistance_spin)
        self.inject_fault_button = QPushButton("Inject Fault")
        self.inject_fault_button.setProperty("danger", "true")
        injector_row.addWidget(self.inject_fault_button)
        injector_row.addStretch(1)
        layout.addLayout(injector_row)

        incident_row = QHBoxLayout()
        incident_row.setSpacing(4)
        incident_row.addWidget(QLabel("Incident:"))
        self.incident_combo = QComboBox()
        incident_row.addWidget(self.incident_combo, 1)
        self.incident_status_label = QLabel("No incident")
        self.incident_status_label.setProperty("role", "mono")
        self.incident_status_label.setFont(mono_font(8))
        self.incident_status_label.setStyleSheet(f"color: {ACCENT};")
        incident_row.addWidget(self.incident_status_label)
        layout.addLayout(incident_row)

        self.customer_label = QLabel("Customer census: no active fault")
        self.customer_label.setProperty("role", "mono")
        self.customer_label.setFont(mono_font(7))
        self.customer_label.setWordWrap(True)
        layout.addWidget(self.customer_label)
        self.switching_label = QLabel("Switching sequence: —")
        self.switching_label.setProperty("role", "mono")
        self.switching_label.setFont(mono_font(7))
        self.switching_label.setWordWrap(True)
        layout.addWidget(self.switching_label)

        layout.addWidget(QLabel("Probable Fault Segment Ranking"))
        self.segment_table = QTableWidget()
        configure_table(
            self.segment_table,
            ["Rank", "Segment", "From", "To", "Conf", "Surge", "Evidence"],
        )
        self.segment_table.setMinimumHeight(72)
        self.segment_table.setMaximumHeight(88)
        layout.addWidget(self.segment_table)

        layout.addWidget(QLabel("Candidate Tie Restoration Audit"))
        self.tie_table = QTableWidget()
        configure_table(
            self.tie_table,
            [
                "Tie Switch",
                "Isolation",
                "Radiality",
                "PowerFlow",
                "Min V",
                "Restored kW",
                "Selected",
                "Rejection",
            ],
        )
        self.tie_table.setMinimumHeight(80)
        self.tie_table.setMaximumHeight(100)
        layout.addWidget(self.tie_table)

        action_row = QHBoxLayout()
        action_row.setSpacing(4)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Operator notes")
        action_row.addWidget(self.notes_edit, 1)
        self.approve_button = QPushButton("Approve Switching")
        self.approve_button.setProperty("success", "true")
        self.reject_button = QPushButton("Reject")
        self.reject_button.setProperty("danger", "true")
        self.resolve_button = QPushButton("Resolve")
        self.approve_button.setEnabled(False)
        self.reject_button.setEnabled(False)
        self.resolve_button.setEnabled(False)
        action_row.addWidget(self.approve_button)
        action_row.addWidget(self.reject_button)
        action_row.addWidget(self.resolve_button)
        layout.addLayout(action_row)

        layout.addWidget(QLabel("Ecrio MCPTT_PTT / IMS Transcript"))
        self.transcript_view = QPlainTextEdit()
        self.transcript_view.setReadOnly(True)
        self.transcript_view.setMaximumHeight(74)
        layout.addWidget(self.transcript_view, 1)

        self.inject_fault_button.clicked.connect(self.inject_fault)
        self.incident_combo.currentIndexChanged.connect(self._on_incident_changed)
        self.approve_button.clicked.connect(self.approve_selected)
        self.reject_button.clicked.connect(self.reject_selected)
        self.resolve_button.clicked.connect(self.resolve_selected)

    def inject_fault(self) -> None:
        bus = self.fault_bus_combo.currentText().strip()
        if not bus:
            return
        selected = self.fault_type_combo.currentText()
        fault_type: Literal["SLG", "LL", "THREE_PHASE"] = (
            "SLG"
            if selected == "SLG"
            else "LL"
            if selected == "LL"
            else "THREE_PHASE"
        )
        self.engine.inject_scenario(
            ScenarioInjectionRequest(
                injection_type="FEEDER_FAULT",
                target_asset=bus,
                fault_type=fault_type,
                severity=1.0,
                notes="ETAP CAD Fault Workbench quick injector",
            )
        )

    def _selected_incident(self) -> FlisrIncidentRecord | None:
        if self.selected_incident_id is None:
            return None
        for incident in self._incidents:
            if incident.incident_id == self.selected_incident_id:
                return incident
        return None

    def select_incident(self, incident_id: str) -> bool:
        for index in range(self.incident_combo.count()):
            if self.incident_combo.itemData(index) == incident_id:
                self.incident_combo.setCurrentIndex(index)
                self.selected_incident_id = incident_id
                self._refresh_details()
                return True
        return False

    def approve_selected(self) -> None:
        incident = self._selected_incident()
        if incident is not None:
            self.engine.approve_flisr(
                incident.incident_id,
                "operator-1",
                self.notes_edit.text().strip() or "approved via ETAP CAD workbench",
            )

    def reject_selected(self) -> None:
        incident = self._selected_incident()
        if incident is not None:
            self.engine.reject_flisr(
                incident.incident_id,
                "operator-1",
                self.notes_edit.text().strip() or "manual hold via ETAP CAD workbench",
            )

    def resolve_selected(self) -> None:
        incident = self._selected_incident()
        if incident is not None:
            self.engine.resolve_flisr(
                incident.incident_id,
                "operator-1",
                self.notes_edit.text().strip() or "field restoration complete",
            )

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        bus_ids = sorted(
            str(node.inspector_details.get("bus_id", node.node_id.split(":")[-1]))
            for node in bundle.topology.nodes
            if node.asset_type in ("BUS", "SUBSTATION")
        )
        if bus_ids != self._bus_ids:
            current = self.fault_bus_combo.currentText()
            self._bus_ids = bus_ids
            self.fault_bus_combo.blockSignals(True)
            self.fault_bus_combo.clear()
            self.fault_bus_combo.addItems(bus_ids)
            if current in bus_ids:
                self.fault_bus_combo.setCurrentText(current)
            elif bus_ids:
                preferred = "671" if "671" in bus_ids else bus_ids[0]
                self.fault_bus_combo.setCurrentText(preferred)
            self.fault_bus_combo.blockSignals(False)
        incidents = sorted(
            (
                item
                for item in bundle.flisr_incidents
                if item.feeder_id == bundle.feeder_id
            ),
            key=lambda item: (item.detected_step, item.incident_id),
            reverse=True,
        )
        self._incidents = incidents
        current_ids = {item.incident_id for item in incidents}
        new_ids = current_ids - self._known_incident_ids
        self._known_incident_ids |= current_ids
        previous = self.selected_incident_id
        if new_ids:
            newest = max(
                (item for item in incidents if item.incident_id in new_ids),
                key=lambda item: (item.detected_step, item.incident_id),
            )
            previous = newest.incident_id
        elif previous not in current_ids:
            previous = incidents[0].incident_id if incidents else None
        self.selected_incident_id = previous
        self.incident_combo.blockSignals(True)
        self.incident_combo.clear()
        selected_index = 0
        for index, incident in enumerate(incidents):
            self.incident_combo.addItem(
                f"step {incident.detected_step} · {incident.status.value} · "
                f"{incident.plan.fault_type.value} @ "
                f"{incident.plan.suspected_section or '—'}",
                incident.incident_id,
            )
            if incident.incident_id == self.selected_incident_id:
                selected_index = index
        if incidents:
            self.incident_combo.setCurrentIndex(selected_index)
        self.incident_combo.blockSignals(False)
        self._refresh_details()

    def _on_incident_changed(self, index: int) -> None:
        if index < 0:
            return
        data = self.incident_combo.itemData(index)
        if isinstance(data, str):
            self.selected_incident_id = data
        self._refresh_details()

    def _refresh_details(self) -> None:
        incident = self._selected_incident()
        bundle = self.last_bundle
        if incident is None:
            self.incident_status_label.setText("No incident")
            self.customer_label.setText("Customer census: no active fault")
            self.switching_label.setText("Switching sequence: —")
            set_table_rows(self.segment_table, [])
            set_table_rows(self.tie_table, [])
            self.approve_button.setEnabled(False)
            self.reject_button.setEnabled(False)
            self.resolve_button.setEnabled(False)
            self.transcript_view.setPlainText(
                "No FLISR incident selected. Inject a feeder fault or run Scenario B."
            )
            return
        plan = incident.plan
        self.incident_status_label.setText(
            f"{incident.status.value} · switching_authorized={incident.switching_authorized}"
        )
        self.incident_status_label.setStyleSheet(
            f"color: {FAULT_CRITICAL if incident.status.value == 'AWAITING_APPROVAL' else ACCENT};"
        )
        self.approve_button.setEnabled(incident.status.value == "AWAITING_APPROVAL")
        self.reject_button.setEnabled(incident.status.value == "AWAITING_APPROVAL")
        self.resolve_button.setEnabled(
            incident.status.value
            in ("APPROVED_SWITCHING_SIMULATED", "REJECTED_MANUAL_HOLD")
        )
        if plan.customer_impact is not None:
            impact = plan.customer_impact
            self.customer_label.setText(
                f"Customers affected {impact.affected_customers} · restored "
                f"{impact.restored_customers} · isolated {impact.isolated_customers} · "
                f"SAIDI saved {impact.estimated_saidi_minutes_saved:.1f} min · "
                f"restored {plan.restored_kw:.1f} kW · requires_operator_approval="
                f"{plan.requires_operator_approval}"
            )
        else:
            self.customer_label.setText(
                f"Fault {plan.fault_type.value} @ {plan.suspected_section or '—'} · "
                f"restored {plan.restored_kw:.1f} kW · requires_operator_approval="
                f"{plan.requires_operator_approval}"
            )
        steps = sorted(plan.switching_sequence, key=lambda item: item.order)
        self.switching_label.setText(
            "Switching: "
            + (
                " → ".join(
                    f"{item.action} {item.switch_name.split('.')[-1]}"
                    for item in steps
                )
                if steps
                else "isolation only (no tie restoration)"
            )
        )
        set_table_rows(
            self.segment_table,
            [
                [
                    index + 1,
                    candidate.line_name,
                    candidate.from_bus,
                    candidate.to_bus,
                    f"{candidate.confidence:.2f}",
                    f"{candidate.surge_ratio:.2f}",
                    candidate.evidence,
                ]
                for index, candidate in enumerate(plan.candidate_fault_locations)
            ],
        )
        self.segment_table.resizeColumnsToContents()
        self.segment_table.horizontalHeader().setStretchLastSection(True)
        set_table_rows(
            self.tie_table,
            [
                [
                    evaluation.tie_switch_name,
                    "PASS" if evaluation.isolation_passed else "FAIL",
                    "PASS" if evaluation.radiality_passed else "FAIL",
                    "PASS" if evaluation.powerflow_passed else "FAIL",
                    f"{evaluation.min_voltage_pu:.3f}"
                    if evaluation.min_voltage_pu is not None
                    else "—",
                    f"{evaluation.restored_kw:.1f}",
                    "YES" if evaluation.selected else "NO",
                    evaluation.rejection_reason or "",
                ]
                for evaluation in plan.candidate_plans_evaluated
            ],
        )
        self.tie_table.resizeColumnsToContents()
        self.tie_table.horizontalHeader().setStretchLastSection(True)
        if bundle is not None:
            matching = [
                item for item in bundle.escalations if item.alert_id == incident.incident_id
            ]
            if not matching:
                matching = list(bundle.escalations)[-8:]
            lines = [
                f"[{format_timestamp(t.timestamp_utc)}] {t.channel_type} "
                f"{t.sender_role}->{','.join(t.recipient_roles)}: {t.message_text} "
                f"[requires_operator_approval={t.requires_operator_approval}, "
                f"auto_disconnect={t.auto_disconnect}]"
                for t in matching[-20:]
            ]
            self.transcript_view.setPlainText(
                "\n".join(lines)
                if lines
                else "No MCPTT transcript recorded yet for this incident."
            )
