"""Screen 4 — Module 2 Fault Management & FLISR Workbench."""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.sld_view import SingleLineDiagramView
from gridmind.desktop.theme import (
    ACCENT,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    mono_font,
)
from gridmind.desktop.widgets import configure_table, format_timestamp, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import FlisrIncidentRecord, ScenarioInjectionRequest


class FaultScreen(BaseScreen):
    """Schneider-style ADMS incident browser + FLISR workbench + mini-SLD."""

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
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        title = QLabel("Fault Management — Module 2 FLISR Workbench")
        title.setProperty("role", "title")
        layout.addWidget(title)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)

        # ----------------------------- left workbench ---------------------- #
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(6)

        self.safety_banner = QLabel(
            "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE · "
            "requires_operator_approval=True · all switching is simulated advisory only"
        )
        self.safety_banner.setProperty("role", "warningBanner")
        self.safety_banner.setFont(mono_font(8))
        left_layout.addWidget(self.safety_banner)

        injector_box = QGroupBox("Quick Fault Injector (bounded OpenDSS fault)")
        injector_layout = QHBoxLayout(injector_box)
        injector_layout.addWidget(QLabel("Bus:"))
        self.fault_bus_combo = QComboBox()
        self.fault_bus_combo.setMinimumWidth(90)
        injector_layout.addWidget(self.fault_bus_combo)
        injector_layout.addWidget(QLabel("Type:"))
        self.fault_type_combo = QComboBox()
        self.fault_type_combo.addItems(["SLG", "LL", "THREE_PHASE"])
        injector_layout.addWidget(self.fault_type_combo)
        injector_layout.addWidget(QLabel("R (Ω):"))
        self.fault_resistance_spin = QDoubleSpinBox()
        self.fault_resistance_spin.setDecimals(3)
        self.fault_resistance_spin.setRange(0.01, 1.0)
        self.fault_resistance_spin.setSingleStep(0.01)
        self.fault_resistance_spin.setValue(0.01)
        self.fault_resistance_spin.setEnabled(False)
        self.fault_resistance_spin.setToolTip(
            "Bounded injector models OpenDSS fault resistance r_ohm=0.01 Ω"
        )
        injector_layout.addWidget(self.fault_resistance_spin)
        self.inject_fault_button = QPushButton("Inject Fault")
        self.inject_fault_button.setProperty("danger", "true")
        injector_layout.addWidget(self.inject_fault_button)
        injector_layout.addStretch(1)
        left_layout.addWidget(injector_box)

        incident_row = QHBoxLayout()
        incident_row.addWidget(QLabel("Incident:"))
        self.incident_combo = QComboBox()
        self.incident_combo.setMinimumWidth(320)
        incident_row.addWidget(self.incident_combo, 1)
        self.incident_status_label = QLabel("No incident")
        self.incident_status_label.setProperty("role", "mono")
        self.incident_status_label.setFont(mono_font(9))
        self.incident_status_label.setStyleSheet(f"color: {ACCENT};")
        incident_row.addWidget(self.incident_status_label)
        left_layout.addLayout(incident_row)

        self.customer_label = QLabel(
            "Customer census: no active fault — modeled SAIDI saved: 0.0 min"
        )
        self.customer_label.setProperty("role", "mono")
        self.customer_label.setFont(mono_font(8))
        self.customer_label.setWordWrap(True)
        left_layout.addWidget(self.customer_label)

        self.switching_label = QLabel("Switching sequence: —")
        self.switching_label.setProperty("role", "mono")
        self.switching_label.setFont(mono_font(8))
        self.switching_label.setWordWrap(True)
        left_layout.addWidget(self.switching_label)

        left_layout.addWidget(QLabel("Probable Fault Segment Ranking"))
        self.segment_table = QTableWidget()
        configure_table(
            self.segment_table,
            ["Rank", "Segment", "From", "To", "Confidence", "Surge Ratio", "Evidence"],
        )
        self.segment_table.setMinimumHeight(110)
        left_layout.addWidget(self.segment_table)

        left_layout.addWidget(QLabel("Candidate Tie Audit (OpenDSS verified / rejected)"))
        self.tie_table = QTableWidget()
        configure_table(
            self.tie_table,
            [
                "Tie Switch",
                "From",
                "To",
                "Isolation",
                "Radiality",
                "PowerFlow",
                "Min V p.u.",
                "Restored kW",
                "Selected",
                "Rejection Reason",
            ],
        )
        self.tie_table.setMinimumHeight(120)
        left_layout.addWidget(self.tie_table)

        action_row = QHBoxLayout()
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Operator notes (audited in MCPTT transcript)")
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
        left_layout.addLayout(action_row)

        transcript_frame = QFrame()
        transcript_frame.setObjectName("Card")
        transcript_layout = QVBoxLayout(transcript_frame)
        transcript_layout.setContentsMargins(8, 6, 8, 6)
        transcript_title = QLabel("ECRIO MCPTT_PTT / IMS / RCS TRANSCRIPT")
        transcript_title.setProperty("role", "cardTitle")
        transcript_layout.addWidget(transcript_title)
        self.transcript_view = QPlainTextEdit()
        self.transcript_view.setReadOnly(True)
        self.transcript_view.setMaximumHeight(120)
        transcript_layout.addWidget(self.transcript_view)
        left_layout.addWidget(transcript_frame)

        splitter.addWidget(left)

        # ------------------------------ right mini-SLD --------------------- #
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_title = QLabel(
            "Synchronized Mini-SLD — Faulted Section & Restoration Tie Path"
        )
        right_title.setProperty("role", "subtitle")
        right_title.setStyleSheet(f"color: {TEXT_SECONDARY}; font-weight: 600;")
        right_layout.addWidget(right_title)
        self.mini_sld = SingleLineDiagramView(compact=True, auto_fit=True)
        right_layout.addWidget(self.mini_sld, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self.inject_fault_button.clicked.connect(self.inject_fault)
        self.incident_combo.currentIndexChanged.connect(self._on_incident_changed)
        self.approve_button.clicked.connect(self.approve_selected)
        self.reject_button.clicked.connect(self.reject_selected)
        self.resolve_button.clicked.connect(self.resolve_selected)

    # ----------------------------- actions --------------------------------- #
    def inject_fault(self) -> None:
        """Inject one bounded feeder fault at the selected bus / type."""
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
                notes="Desktop Fault Workbench quick injector",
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
        """Select an incident in the combo by id."""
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
                self.notes_edit.text().strip() or "approved via desktop workbench",
            )

    def reject_selected(self) -> None:
        incident = self._selected_incident()
        if incident is not None:
            self.engine.reject_flisr(
                incident.incident_id,
                "operator-1",
                self.notes_edit.text().strip() or "manual hold via desktop workbench",
            )

    def resolve_selected(self) -> None:
        incident = self._selected_incident()
        if incident is not None:
            self.engine.resolve_flisr(
                incident.incident_id,
                "operator-1",
                self.notes_edit.text().strip() or "field restoration complete",
            )

    # ----------------------------- update ---------------------------------- #
    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh topology, incident list, candidate tables and transcript."""
        self.last_bundle = bundle
        topology = bundle.topology
        bus_ids = sorted(
            str(node.inspector_details.get("bus_id", node.node_id.split(":")[-1]))
            for node in topology.nodes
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

        substation_kw: float | None = None
        if bundle.history:
            substation_kw = float(bundle.history[-1].substation_import_kw)
        ntl_buses = {
            str(case.bus_id).lower() for case in bundle.ntl_cases.cases if case.bus_id
        }
        self.mini_sld.set_topology(
            topology,
            substation_import_kw=substation_kw,
            ntl_buses=ntl_buses,
        )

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
            label = (
                f"step {incident.detected_step} · {incident.status.value} · "
                f"{incident.plan.fault_type.value} @ "
                f"{incident.plan.suspected_section or '—'} · "
                f"{incident.incident_id[:8]}"
            )
            self.incident_combo.addItem(label, incident.incident_id)
            if incident.incident_id == self.selected_incident_id:
                selected_index = index
        if incidents:
            self.incident_combo.setCurrentIndex(selected_index)
        self.incident_combo.blockSignals(False)
        self._refresh_details()

        if self.selected_incident_id is not None:
            selected = self._selected_incident()
            if selected is not None and selected.plan.suspected_section:
                suspected = selected.plan.suspected_section.split(".")[-1].lower()
                for edge_id, edge_item in self.mini_sld.edge_items.items():
                    label = str(edge_item.payload.get("label", "")).lower()
                    if suspected in label or label.endswith(suspected):
                        self.mini_sld.select_asset(edge_id)
                        break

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
            self.customer_label.setText(
                "Customer census: no active fault — modeled SAIDI saved: 0.0 min"
            )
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
        self.approve_button.setEnabled(
            incident.status.value == "AWAITING_APPROVAL"
        )
        self.reject_button.setEnabled(
            incident.status.value == "AWAITING_APPROVAL"
        )
        self.resolve_button.setEnabled(
            incident.status.value
            in ("APPROVED_SWITCHING_SIMULATED", "REJECTED_MANUAL_HOLD")
        )
        if plan.customer_impact is not None:
            impact = plan.customer_impact
            self.customer_label.setText(
                f"Customer census: affected {impact.affected_customers} · "
                f"restored {impact.restored_customers} · isolated {impact.isolated_customers} · "
                f"critical loads {impact.critical_loads_restored}/"
                f"{impact.critical_loads_affected} restored · "
                f"modeled SAIDI saved {impact.estimated_saidi_minutes_saved:.1f} min · "
                f"unserved {plan.unserved_kw:.1f} kW · restored {plan.restored_kw:.1f} kW · "
                f"radiality={plan.radiality_verified} · powerflow={plan.powerflow_verified} · "
                f"requires_operator_approval={plan.requires_operator_approval}"
            )
        else:
            self.customer_label.setText(
                f"Fault {plan.fault_type.value} @ {plan.suspected_section or '—'} · "
                f"unserved {plan.unserved_kw:.1f} kW · restored {plan.restored_kw:.1f} kW · "
                f"requires_operator_approval={plan.requires_operator_approval}"
            )
        steps = sorted(plan.switching_sequence, key=lambda item: item.order)
        sequence = (
            " → ".join(
                f"{item.action} {item.switch_name.split('.')[-1]}" for item in steps
            )
            if steps
            else "isolation only (no tie restoration)"
        )
        self.switching_label.setText(
            f"Switching sequence (operator-approved simulation): {sequence}"
        )

        segment_rows: list[list[object]] = [
            [
                index + 1,
                candidate.line_name,
                candidate.from_bus,
                candidate.to_bus,
                f"{candidate.confidence:.3f}",
                f"{candidate.surge_ratio:.2f}",
                candidate.evidence,
            ]
            for index, candidate in enumerate(plan.candidate_fault_locations)
        ]
        set_table_rows(self.segment_table, segment_rows)
        self.segment_table.resizeColumnsToContents()
        self.segment_table.horizontalHeader().setStretchLastSection(True)

        tie_rows: list[list[object]] = [
            [
                evaluation.tie_switch_name,
                evaluation.from_bus,
                evaluation.to_bus,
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
        ]
        set_table_rows(self.tie_table, tie_rows)
        self.tie_table.resizeColumnsToContents()
        self.tie_table.horizontalHeader().setStretchLastSection(True)

        if bundle is not None:
            matching = [
                item
                for item in bundle.escalations
                if item.alert_id == incident.incident_id
            ]
            if not matching:
                matching = list(bundle.escalations)[-10:]
            lines = []
            for transcript in matching[-30:]:
                lines.append(
                    f"[{format_timestamp(transcript.timestamp_utc)}] "
                    f"{transcript.channel_type} {transcript.sender_role} -> "
                    f"{','.join(transcript.recipient_roles)} "
                    f"({transcript.talkgroup_id}): {transcript.message_text} "
                    f"[requires_operator_approval={transcript.requires_operator_approval}, "
                    f"auto_disconnect={transcript.auto_disconnect}, "
                    f"{transcript.delivery_status}]"
                )
            self.transcript_view.setPlainText(
                "\n".join(lines)
                if lines
                else "No MCPTT transcript recorded yet for this incident."
            )
