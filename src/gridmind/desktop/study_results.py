"""Bottom tabbed ETAP spreadsheet Study Results panel (v6 alarm & export tools)."""

from __future__ import annotations

import csv
from collections.abc import Iterable, Sequence
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.project_store import ProjectPreferences
from gridmind.desktop.theme import (
    BORDER,
    CAUTION_BG,
    CAUTION_TEXT,
    CRITICAL_BG,
    CRITICAL_TEXT,
    PANEL_HEADER_BG,
    TEXT_PRIMARY,
    severity_color,
)
from gridmind.desktop.widgets import configure_table, format_timestamp, set_table_rows
from gridmind.desktop.worker import DesktopStateBundle
from gridmind.schemas import EcrioAlertEnvelope

_BASE_KV = 4.16
_ALARM_STATE_ACTIVE = "Active"
_ALARM_STATE_ACK = "Acknowledged"
_ALARM_STATE_RESOLVED = "Resolved"


class StudyResultsPanel(QWidget):
    """Six-tab spreadsheet: buses, branches, DER, decisions, alarms, inspector."""

    locate_asset_requested: Signal = Signal(str)
    alarms_changed: Signal = Signal()
    status_message: Signal = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.last_bundle: DesktopStateBundle | None = None
        self.last_asset_payload: dict[str, object] | None = None
        self.current_asset_id: str | None = None
        self.preferences = ProjectPreferences()
        self._acknowledged_alarm_ids: set[str] = set()
        self._resolved_alarm_ids: set[str] = set()
        self._all_alerts: list[EcrioAlertEnvelope] = []
        self._visible_alerts: list[EcrioAlertEnvelope] = []
        self._alert_by_id: dict[str, EcrioAlertEnvelope] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame()
        header.setStyleSheet(
            f"background-color: {PANEL_HEADER_BG}; border-top: 1px solid {BORDER}; "
            f"border-bottom: 1px solid {BORDER};"
        )
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(8, 3, 8, 3)
        self.title_label = QLabel(
            "Study Results — Load Flow & Thermal Assessment Summary"
        )
        self.title_label.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-weight: 700; background: transparent;"
        )
        header_layout.addWidget(self.title_label)
        layout.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)

        self.bus_table = QTableWidget()
        configure_table(
            self.bus_table,
            [
                "Asset",
                "Type",
                "Va (pu)",
                "Vb (pu)",
                "Vc (pu)",
                "Load (kW)",
                "Loading (%)",
                "Temp (°C)",
                "Status",
            ],
        )
        self._style_spreadsheet(self.bus_table)
        self._configure_bus_columns()

        self.branch_table = QTableWidget()
        configure_table(
            self.branch_table,
            [
                "Asset",
                "Type",
                "Loading %",
                "Hot-Spot °C",
                "% LoL",
                "Health",
                "ONNX Mode",
                "Risk",
            ],
        )
        self._style_spreadsheet(self.branch_table)
        self._configure_branch_columns()

        self.generation_table = QTableWidget()
        configure_table(
            self.generation_table,
            ["Asset", "Type", "Output kW", "SoC %", "Power kW", "EFC", "Status"],
        )
        self._style_spreadsheet(self.generation_table)

        self.decisions_table = QTableWidget()
        configure_table(
            self.decisions_table,
            ["Time", "Loop", "Source → Target", "Action", "Impact"],
        )
        self._style_spreadsheet(self.decisions_table)

        self._build_alarms_tab()

        self.inspector_table = QTableWidget()
        configure_table(self.inspector_table, ["Property", "Value"])
        self._style_spreadsheet(self.inspector_table)
        self.inspector_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.inspector_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )

        self.tabs.addTab(self.bus_table, "Bus Results")
        self.tabs.addTab(self.branch_table, "Branch / Transformer")
        self.tabs.addTab(self.generation_table, "Generation && Storage")
        self.tabs.addTab(self.decisions_table, "Cross-Module Decisions")
        self.alarms_tab_index = self.tabs.addTab(
            self.alarms_panel, "Alarms && Warnings (0)"
        )
        self.inspector_tab_index = self.tabs.addTab(
            self.inspector_table, "Asset Inspector"
        )

        for table in (
            self.bus_table,
            self.branch_table,
            self.generation_table,
            self.decisions_table,
            self.alarms_table,
        ):
            table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            table.customContextMenuRequested.connect(
                lambda pos, source=table: self._show_table_context_menu(source, pos)
            )

    # ----------------------------- construction ---------------------------- #
    def _build_alarms_tab(self) -> None:
        self.alarms_panel = QWidget()
        alarms_layout = QVBoxLayout(self.alarms_panel)
        alarms_layout.setContentsMargins(4, 4, 4, 2)
        alarms_layout.setSpacing(4)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(5)
        filter_row.addWidget(QLabel("Severity:"))
        self.alarms_severity_combo = QComboBox()
        self.alarms_severity_combo.addItems(["All", "CRITICAL", "WARNING", "INFO"])
        filter_row.addWidget(self.alarms_severity_combo)
        filter_row.addWidget(QLabel("State:"))
        self.alarms_state_combo = QComboBox()
        self.alarms_state_combo.addItems(["All", "Active", "Acknowledged", "Resolved"])
        filter_row.addWidget(self.alarms_state_combo)
        self.alarms_search_edit = QLineEdit()
        self.alarms_search_edit.setPlaceholderText("Filter alarms by ID, asset or summary…")
        self.alarms_search_edit.setClearButtonEnabled(True)
        filter_row.addWidget(self.alarms_search_edit, 1)

        self.acknowledge_button = QPushButton("Acknowledge")
        self.resolve_button = QPushButton("Resolve")
        self.acknowledge_all_button = QPushButton("Acknowledge All")
        self.locate_alarm_button = QPushButton("Locate on SLD")
        self.export_alarms_button = QPushButton("Export Alarms CSV…")
        self.acknowledge_button.setProperty("accent", "true")
        self.resolve_button.setProperty("success", "true")
        for button in (
            self.acknowledge_button,
            self.resolve_button,
            self.acknowledge_all_button,
            self.locate_alarm_button,
            self.export_alarms_button,
        ):
            filter_row.addWidget(button)
        alarms_layout.addLayout(filter_row)

        self.alarms_table = QTableWidget()
        configure_table(
            self.alarms_table,
            ["Alert ID", "Time", "Severity", "Module", "Asset", "State", "Summary"],
        )
        self._style_spreadsheet(self.alarms_table)
        self.alarms_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.alarms_table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.ResizeToContents
        )
        self.alarms_table.horizontalHeader().setSectionResizeMode(
            6, QHeaderView.ResizeMode.Stretch
        )
        alarms_layout.addWidget(self.alarms_table, 1)

        self.alarms_severity_combo.currentIndexChanged.connect(
            self._refresh_alarm_rows
        )
        self.alarms_state_combo.currentIndexChanged.connect(
            self._refresh_alarm_rows
        )
        self.alarms_search_edit.textChanged.connect(self._refresh_alarm_rows)
        self.acknowledge_button.clicked.connect(self.acknowledge_selected)
        self.resolve_button.clicked.connect(self.resolve_selected)
        self.acknowledge_all_button.clicked.connect(self.acknowledge_all)
        self.locate_alarm_button.clicked.connect(self.locate_selected_alarm)
        self.export_alarms_button.clicked.connect(self._export_alarms_dialog)

    @staticmethod
    def _style_spreadsheet(table: QTableWidget) -> None:
        table.setWordWrap(False)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().setDefaultSectionSize(20)

    def _configure_bus_columns(self) -> None:
        widths = (140, 95, 75, 75, 75, 90, 90, 80)
        header = self.bus_table.horizontalHeader()
        header.setStretchLastSection(False)
        for column, width in enumerate(widths):
            self.bus_table.setColumnWidth(column, width)
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)

    def _configure_branch_columns(self) -> None:
        widths = (120, 110, 85, 85, 80, 75, 130)
        header = self.branch_table.horizontalHeader()
        header.setStretchLastSection(False)
        for column, width in enumerate(widths):
            self.branch_table.setColumnWidth(column, width)
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)

    @staticmethod
    def _tint_row(
        table: QTableWidget, row: int, background: str, foreground: str
    ) -> None:
        for column in range(table.columnCount()):
            item = table.item(row, column)
            if item is None:
                continue
            item.setBackground(QBrush(QColor(background)))
            item.setForeground(QBrush(QColor(foreground)))

    def show_inspector(self) -> None:
        self.tabs.setCurrentIndex(self.inspector_tab_index)

    def select_tab(self, title: str) -> bool:
        normalized = title.replace("&&", "&")
        for index in range(self.tabs.count()):
            text = self.tabs.tabText(index).replace("&&", "&")
            if text.startswith(normalized):
                self.tabs.setCurrentIndex(index)
                return True
        return False

    # --------------------------- preferences ------------------------------- #
    def apply_preferences(self, preferences: ProjectPreferences) -> None:
        """Apply unit / precision preferences immediately to headers and rows."""
        self.preferences = preferences
        voltage_label = "kV" if preferences.voltage_unit == "kV" else "pu"
        temp_label = "°F" if preferences.temp_unit == "F" else "°C"
        for column, phase in enumerate(("Va", "Vb", "Vc"), start=2):
            self.bus_table.setHorizontalHeaderItem(
                column, QTableWidgetItem(f"{phase} ({voltage_label})")
            )
        self.bus_table.setHorizontalHeaderItem(
            7, QTableWidgetItem(f"Temp ({temp_label})")
        )
        self.branch_table.setHorizontalHeaderItem(
            3, QTableWidgetItem(f"Hot-Spot {temp_label}")
        )
        if self.last_bundle is not None:
            self.update_bundle(self.last_bundle)
        if self.last_asset_payload is not None:
            self._render_inspector(self.last_asset_payload)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        self._update_bus_results(bundle)
        self._update_branch_results(bundle)
        self._update_generation_results(bundle)
        self._update_decisions(bundle)
        self._update_alarms(bundle)

    # --------------------------- formatting -------------------------------- #
    def _format_voltage(self, value_pu: float) -> str:
        precision = int(self.preferences.decimal_precision)
        if self.preferences.voltage_unit == "kV":
            return f"{value_pu * _BASE_KV:.{precision}f}"
        return f"{value_pu:.{precision}f}"

    def _format_temp(self, value_c: float) -> str:
        if self.preferences.temp_unit == "F":
            return f"{value_c * 9.0 / 5.0 + 32.0:.1f}"
        return f"{value_c:.1f}"

    def _phase_voltage_text(self, details: dict[str, object], phase: str) -> str:
        phase_map = details.get("phase_voltages_pu")
        if not isinstance(phase_map, dict):
            return "—"
        raw = phase_map.get(phase)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return self._format_voltage(float(raw))
        return "—"

    @staticmethod
    def _load_kw_text(asset_type: str, details: dict[str, object]) -> str:
        raw: object = None
        if asset_type == "CONSUMER_LOAD":
            raw = details.get("actual_kw")
        elif asset_type in ("PV_DER", "WIND_DER"):
            raw = details.get("output_kw")
        elif asset_type == "BESS":
            raw = details.get("power_kw")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return f"{abs(float(raw)):.1f}"
        return "—"

    # ----------------------------- bus results ----------------------------- #
    def _update_bus_results(self, bundle: DesktopStateBundle) -> None:
        order = {
            "SUBSTATION": 0,
            "BUS": 1,
            "TRANSFORMER": 2,
            "PV_DER": 3,
            "WIND_DER": 3,
            "BESS": 4,
            "CONSUMER_LOAD": 5,
        }
        type_labels = {
            "SUBSTATION": "Substation",
            "BUS": "Bus",
            "TRANSFORMER": "Transformer",
            "PV_DER": "PV DER",
            "WIND_DER": "Wind DER",
            "BESS": "BESS",
            "CONSUMER_LOAD": "Load",
        }
        nodes = sorted(
            bundle.topology.nodes,
            key=lambda node: (order.get(node.asset_type, 9), node.node_id),
        )
        rows: list[list[object]] = []
        statuses: list[str] = []
        asset_ids: list[str] = []
        for node in nodes:
            details = node.inspector_details
            voltage = float(node.voltage_pu)
            loading = float(node.loading_pct)
            temp_value = details.get("hot_spot_c")
            temp = (
                self._format_temp(float(temp_value))
                if isinstance(temp_value, (int, float))
                and not isinstance(temp_value, bool)
                else "—"
            )
            if loading >= 100.0:
                status = f"Overloaded ({loading:.1f}%)"
            elif (
                node.status in ("FAULTED", "CRITICAL")
                or voltage < 0.95
                or voltage > 1.05
            ):
                status = "Critical"
            elif node.status == "WARNING" or voltage < 0.97 or voltage > 1.03:
                status = "Caution — Range A"
            elif node.asset_type in ("PV_DER", "WIND_DER", "BESS"):
                status = "Generation"
            else:
                status = "Normal"
            if node.asset_type == "BUS":
                asset = f"Bus {details.get('bus_id', node.node_id.split(':')[-1])}"
            elif node.asset_type == "TRANSFORMER":
                asset = (node.label or node.node_id).split(".")[-1]
            elif node.asset_type == "SUBSTATION":
                asset = "Utility Grid"
            else:
                asset = node.label or node.node_id
            rows.append(
                [
                    asset,
                    type_labels.get(node.asset_type, node.asset_type),
                    self._phase_voltage_text(details, "A"),
                    self._phase_voltage_text(details, "B"),
                    self._phase_voltage_text(details, "C"),
                    self._load_kw_text(node.asset_type, details),
                    f"{loading:.1f}",
                    temp,
                    status,
                ]
            )
            statuses.append(status)
            asset_ids.append(node.node_id)
        set_table_rows(self.bus_table, rows)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for row_index, status in enumerate(statuses):
            for column in range(self.bus_table.columnCount()):
                item = self.bus_table.item(row_index, column)
                if item is None:
                    continue
                item.setTextAlignment(
                    right if column in (2, 3, 4, 5, 6, 7) else left
                )
                if column == 0 and row_index < len(asset_ids):
                    item.setData(Qt.ItemDataRole.UserRole, asset_ids[row_index])
            if status.startswith("Overloaded") or status == "Critical":
                self._tint_row(
                    self.bus_table, row_index, CRITICAL_BG, CRITICAL_TEXT
                )
            elif status.startswith("Caution"):
                self._tint_row(
                    self.bus_table, row_index, CAUTION_BG, CAUTION_TEXT
                )
        self._configure_bus_columns()

    # --------------------------- branch results ---------------------------- #
    def _update_branch_results(self, bundle: DesktopStateBundle) -> None:
        rows: list[list[object]] = []
        severities: list[str] = []
        asset_ids: list[str | None] = []
        assets = list(bundle.fleet.assets) if bundle.fleet is not None else []
        node_ids = {node.node_id for node in bundle.topology.nodes}
        for risk in sorted(assets, key=lambda item: item.asset_id):
            loading = float(risk.load_factor_k) * 100.0
            hot_spot = (
                risk.hot_spot_c * 9.0 / 5.0 + 32.0
                if self.preferences.temp_unit == "F"
                else risk.hot_spot_c
            )
            rows.append(
                [
                    risk.asset_id,
                    "Transformer",
                    f"{loading:.1f}",
                    f"{hot_spot:.1f}",
                    f"{risk.cumulative_lol_pct:.4f}",
                    f"{risk.health_index:.1f}",
                    risk.fault_mode.value,
                    risk.risk_level.value,
                ]
            )
            if loading >= 100.0 or risk.risk_level.value == "CRITICAL":
                severities.append("critical")
            elif risk.risk_level.value in ("HIGH", "ELEVATED"):
                severities.append("warning")
            else:
                severities.append("normal")
            candidate = f"transformer:{risk.asset_id}"
            asset_ids.append(candidate if candidate in node_ids else None)
        if not assets:
            for node in bundle.topology.nodes:
                if node.asset_type != "TRANSFORMER":
                    continue
                rows.append(
                    [
                        (node.label or node.node_id).split(".")[-1],
                        "Transformer",
                        f"{float(node.loading_pct):.1f}",
                        "—",
                        "—",
                        "—",
                        "NORMAL",
                        str(node.status),
                    ]
                )
                severities.append("normal")
                asset_ids.append(node.node_id)
        for edge in bundle.topology.edges:
            if edge.edge_type not in (
                "FEEDER_LINE",
                "SECTIONALIZING_SWITCH",
                "TIE_SWITCH",
            ):
                continue
            rows.append(
                [
                    (edge.label or edge.edge_id).split(".")[-1],
                    edge.edge_type,
                    f"{float(edge.loading_pct):.1f}",
                    "—",
                    "—",
                    "—",
                    "—",
                    "FAULTED" if edge.is_faulted_segment else "NORMAL",
                ]
            )
            severities.append("critical" if edge.is_faulted_segment else "normal")
            asset_ids.append(edge.edge_id)
        set_table_rows(self.branch_table, rows)
        for row_index, severity in enumerate(severities):
            if severity == "critical":
                self._tint_row(
                    self.branch_table, row_index, CRITICAL_BG, CRITICAL_TEXT
                )
            elif severity == "warning":
                self._tint_row(
                    self.branch_table, row_index, CAUTION_BG, CAUTION_TEXT
                )
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for row_index in range(self.branch_table.rowCount()):
            for column in range(self.branch_table.columnCount()):
                item = self.branch_table.item(row_index, column)
                if item is not None:
                    item.setTextAlignment(
                        right if column in (2, 3, 4, 5) else left
                    )
            first_item = self.branch_table.item(row_index, 0)
            if (
                first_item is not None
                and row_index < len(asset_ids)
                and asset_ids[row_index] is not None
            ):
                first_item.setData(Qt.ItemDataRole.UserRole, asset_ids[row_index])
        self._configure_branch_columns()

    # -------------------------- generation results ------------------------- #
    def _update_generation_results(self, bundle: DesktopStateBundle) -> None:
        status = bundle.microgrid_status
        rows: list[list[object]] = []
        asset_ids: list[str | None] = []
        for node in sorted(bundle.topology.nodes, key=lambda item: item.node_id):
            if node.asset_type not in ("PV_DER", "WIND_DER", "BESS"):
                continue
            details = node.inspector_details
            output = details.get("output_kw")
            soc = details.get("soc_pct")
            power = details.get("power_kw")
            if node.asset_type == "BESS":
                soc_text = (
                    f"{float(soc):.1f}"
                    if isinstance(soc, (int, float))
                    else f"{status.bess_soc_pct:.1f}"
                )
                power_text = (
                    f"{float(power):+.1f}"
                    if isinstance(power, (int, float))
                    else f"{status.bess_power_kw:+.1f}"
                )
                rows.append(
                    [
                        node.label or node.node_id,
                        "BESS",
                        f"{abs(float(power)) if isinstance(power, (int, float)) else 0.0:.1f}",
                        soc_text,
                        power_text,
                        f"{status.bess_efc_cumulative:.4f}",
                        str(details.get("mode", "IDLE")),
                    ]
                )
            else:
                rows.append(
                    [
                        node.label or node.node_id,
                        node.asset_type,
                        f"{float(output) if isinstance(output, (int, float)) else 0.0:.1f}",
                        "—",
                        "—",
                        "—",
                        "Generation",
                    ]
                )
            asset_ids.append(node.node_id)
        rows.append(
            [
                "Flexible Load Shift",
                "DR",
                f"{status.flexible_load_shifted_kw:.2f}",
                "—",
                "—",
                "—",
                status.operating_condition,
            ]
        )
        asset_ids.append(None)
        rows.append(
            [
                "ToU Savings",
                "EMS",
                f"{status.cumulative_savings_usd:.2f}",
                "—",
                "—",
                "—",
                f"${status.cumulative_savings_usd:.2f}",
            ]
        )
        asset_ids.append(None)
        set_table_rows(self.generation_table, rows)
        for row_index, asset_id in enumerate(asset_ids):
            if asset_id is None:
                continue
            item = self.generation_table.item(row_index, 0)
            if item is not None:
                item.setData(Qt.ItemDataRole.UserRole, asset_id)
        self.generation_table.resizeColumnsToContents()
        self.generation_table.horizontalHeader().setStretchLastSection(True)

    # ------------------------- cross-module decisions ---------------------- #
    def _update_decisions(self, bundle: DesktopStateBundle) -> None:
        directives = sorted(
            bundle.directives, key=lambda item: item.timestamp, reverse=True
        )
        rows: list[list[object]] = []
        tooltips: list[str] = []
        for directive in directives[:100]:
            action = str(directive.action_taken).replace("\n", " ")
            impact = str(directive.quantified_impact).replace("\n", " ")
            rows.append(
                [
                    format_timestamp(directive.timestamp),
                    str(directive.loop_code),
                    f"{directive.source_module} → {directive.target_module}",
                    action,
                    impact,
                ]
            )
            tooltips.append(
                f"{directive.loop_code} | {directive.trigger_signal} | "
                f"{action} | {impact} | channel={directive.ecrio_channel}"
            )
        if not rows:
            rows = [
                [
                    "--:--:--",
                    "—",
                    "—",
                    "No cross-module directives yet",
                    "Run a simulation step",
                ]
            ]
            tooltips = ["No cross-module directives yet"]
        set_table_rows(self.decisions_table, rows)
        for row_index, tooltip in enumerate(tooltips):
            for column in range(self.decisions_table.columnCount()):
                item = self.decisions_table.item(row_index, column)
                if item is not None:
                    item.setToolTip(tooltip)
        self.decisions_table.resizeColumnsToContents()
        self.decisions_table.horizontalHeader().setStretchLastSection(True)

    # ---------------------------- alarms tab ------------------------------- #
    @property
    def acknowledged_alarm_ids(self) -> set[str]:
        return set(self._acknowledged_alarm_ids)

    @property
    def resolved_alarm_ids(self) -> set[str]:
        return set(self._resolved_alarm_ids)

    @property
    def active_unacknowledged_count(self) -> int:
        return sum(
            1
            for alert in self._all_alerts
            if self._alert_state(alert.alert_id) == _ALARM_STATE_ACTIVE
        )

    def set_alarm_state(
        self,
        acknowledged: Iterable[str],
        resolved: Iterable[str],
    ) -> None:
        """Restore acknowledged/resolved IDs from a project file."""
        self._acknowledged_alarm_ids = {str(item) for item in acknowledged}
        self._resolved_alarm_ids = {str(item) for item in resolved}
        self._refresh_alarm_rows()

    def _alert_state(self, alert_id: str) -> str:
        if alert_id in self._resolved_alarm_ids:
            return _ALARM_STATE_RESOLVED
        if alert_id in self._acknowledged_alarm_ids:
            return _ALARM_STATE_ACK
        return _ALARM_STATE_ACTIVE

    def update_alarms(self, alerts: Sequence[EcrioAlertEnvelope]) -> None:
        """Replace live alerts and apply ack/resolved state."""
        self._all_alerts = sorted(
            alerts, key=lambda item: item.timestamp_utc, reverse=True
        )
        self._alert_by_id = {alert.alert_id: alert for alert in self._all_alerts}
        self._refresh_alarm_rows()

    def _update_alarms(self, bundle: DesktopStateBundle) -> None:
        self.update_alarms(bundle.alerts)

    def _filtered_alerts(self) -> list[EcrioAlertEnvelope]:
        severity = self.alarms_severity_combo.currentText()
        state_filter = self.alarms_state_combo.currentText()
        needle = self.alarms_search_edit.text().strip().lower()
        filtered: list[EcrioAlertEnvelope] = []
        for alert in self._all_alerts:
            if severity != "All" and alert.severity.value != severity:
                continue
            if state_filter != "All" and self._alert_state(alert.alert_id) != state_filter:
                continue
            if needle:
                haystack = " ".join(
                    [
                        alert.alert_id,
                        alert.asset_id,
                        alert.summary,
                        alert.severity.value,
                        alert.source_module.value,
                    ]
                ).lower()
                if needle not in haystack:
                    continue
            filtered.append(alert)
        return filtered

    def _refresh_alarm_rows(self, *_args: object) -> None:
        if not hasattr(self, "alarms_table"):
            return
        visible = self._filtered_alerts()
        self._visible_alerts = visible
        rows: list[list[object]] = []
        for alert in visible:
            rows.append(
                [
                    alert.alert_id,
                    format_timestamp(alert.timestamp_utc),
                    alert.severity.value,
                    alert.source_module.value,
                    alert.asset_id,
                    self._alert_state(alert.alert_id),
                    alert.summary,
                ]
            )
        set_table_rows(self.alarms_table, rows)
        for row_index, alert in enumerate(visible):
            color = severity_color(alert.severity.value)
            for column in range(self.alarms_table.columnCount()):
                item = self.alarms_table.item(row_index, column)
                if item is None:
                    continue
                item.setToolTip(f"{alert.alert_id} · {alert.summary}")
                if column == 2:
                    item.setForeground(QBrush(QColor(color)))
            if alert.alert_id in self._alert_by_id:
                first = self.alarms_table.item(row_index, 0)
                if first is not None:
                    first.setData(Qt.ItemDataRole.UserRole, alert.alert_id)
                    first.setData(Qt.ItemDataRole.UserRole + 1, alert.asset_id)
            if alert.severity.value == "CRITICAL":
                self._tint_row(
                    self.alarms_table, row_index, CRITICAL_BG, CRITICAL_TEXT
                )
            elif alert.severity.value in ("WARNING", "HIGH"):
                self._tint_row(
                    self.alarms_table, row_index, CAUTION_BG, CAUTION_TEXT
                )
        self.alarms_table.resizeColumnsToContents()
        self.alarms_table.horizontalHeader().setStretchLastSection(True)
        if visible:
            current = self.alarms_table.currentRow()
            if not 0 <= current < len(visible):
                self.alarms_table.selectRow(0)
        else:
            self.alarms_table.clearSelection()
        self.tabs.setTabText(
            self.alarms_tab_index,
            f"Alarms && Warnings ({self.active_unacknowledged_count})",
        )

    def selected_alarm_id(self) -> str | None:
        row = self.alarms_table.currentRow()
        if row < 0:
            selected = self.alarms_table.selectionModel().selectedRows()
            if selected:
                row = selected[0].row()
        if not 0 <= row < len(self._visible_alerts):
            return None
        return self._visible_alerts[row].alert_id

    def select_alarm(self, alert_id: str) -> bool:
        for row, alert in enumerate(self._visible_alerts):
            if alert.alert_id == alert_id:
                self.alarms_table.selectRow(row)
                return True
        return False

    def acknowledge_selected(self) -> bool:
        alert_id = self.selected_alarm_id()
        if alert_id is None:
            return False
        if alert_id in self._resolved_alarm_ids:
            return False
        if alert_id not in self._acknowledged_alarm_ids:
            self._acknowledged_alarm_ids.add(alert_id)
            self.alarms_changed.emit()
        self._refresh_alarm_rows()
        return True

    def resolve_selected(self) -> bool:
        alert_id = self.selected_alarm_id()
        if alert_id is None:
            return False
        if alert_id not in self._resolved_alarm_ids:
            self._resolved_alarm_ids.add(alert_id)
            self.alarms_changed.emit()
        self._refresh_alarm_rows()
        return True

    def acknowledge_all(self) -> int:
        newly: list[str] = []
        for alert in self._all_alerts:
            alert_id = alert.alert_id
            if (
                alert_id not in self._resolved_alarm_ids
                and alert_id not in self._acknowledged_alarm_ids
            ):
                self._acknowledged_alarm_ids.add(alert_id)
                newly.append(alert_id)
        if newly:
            self.alarms_changed.emit()
        self._refresh_alarm_rows()
        return len(newly)

    def locate_selected_alarm(self) -> bool:
        row = self.alarms_table.currentRow()
        if row < 0:
            selected = self.alarms_table.selectionModel().selectedRows()
            if selected:
                row = selected[0].row()
        if not 0 <= row < len(self._visible_alerts):
            return False
        asset_id = self._visible_alerts[row].asset_id
        self.locate_asset_requested.emit(asset_id)
        return True

    def export_alarms_csv(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "Alert ID",
                    "Time",
                    "Severity",
                    "Module",
                    "Asset",
                    "State",
                    "Summary",
                ]
            )
            for alert in self._visible_alerts:
                writer.writerow(
                    [
                        alert.alert_id,
                        format_timestamp(alert.timestamp_utc),
                        alert.severity.value,
                        alert.source_module.value,
                        alert.asset_id,
                        self._alert_state(alert.alert_id),
                        alert.summary,
                    ]
                )
        self.status_message.emit(f"Alarms exported → {dest}")
        return dest

    def _export_alarms_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Alarms CSV",
            str(Path.home() / "gridmind_alarms.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_alarms_csv(filename)

    # ------------------------- table context menus ------------------------- #
    def _table_asset_id(self, table: QTableWidget, row: int) -> str | None:
        if row < 0:
            return None
        item = table.item(row, 0)
        if item is None:
            return None
        raw = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(raw, str) and raw:
            return raw
        return None

    @staticmethod
    def _cell_text(table: QTableWidget, row: int, column: int) -> str:
        item = table.item(row, column)
        return item.text() if item is not None else ""

    def copy_cell(self, table: QTableWidget, row: int, column: int) -> bool:
        if row < 0 or column < 0:
            return False
        text = self._cell_text(table, row, column)
        QApplication.clipboard().setText(text)
        return True

    def copy_row_tsv(self, table: QTableWidget, row: int) -> bool:
        if row < 0:
            return False
        values = [
            self._cell_text(table, row, column)
            for column in range(table.columnCount())
        ]
        QApplication.clipboard().setText("\t".join(values))
        return True

    def export_table_csv(
        self, table: QTableWidget | str, path: str | Path
    ) -> Path:
        """Write a table (headers + rows) to CSV."""
        name_map: dict[str, QTableWidget] = {
            "Bus Results": self.bus_table,
            "Branch / Transformer": self.branch_table,
            "Generation & Storage": self.generation_table,
            "Cross-Module Decisions": self.decisions_table,
            "Alarms & Warnings": self.alarms_table,
            "Asset Inspector": self.inspector_table,
        }
        target = name_map.get(table, self.bus_table) if isinstance(table, str) else table
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        headers: list[str] = []
        for column in range(target.columnCount()):
            header_item = target.horizontalHeaderItem(column)
            headers.append(
                header_item.text() if header_item is not None else f"Column {column + 1}"
            )
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            for row in range(target.rowCount()):
                writer.writerow(
                    [
                        self._cell_text(target, row, column)
                        for column in range(target.columnCount())
                    ]
                )
        self.status_message.emit(f"Table exported → {dest}")
        return dest

    def _prompt_export_table_csv(self, table: QTableWidget) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Table to CSV",
            str(Path.home() / "gridmind_table.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_table_csv(table, filename)

    def locate_table_row(self, table: QTableWidget, row: int) -> bool:
        asset_id = self._table_asset_id(table, row)
        if asset_id is None:
            return False
        self.locate_asset_requested.emit(asset_id)
        return True

    def _default_context_row(self, table: QTableWidget) -> int:
        row = table.currentRow()
        if row < 0:
            selected = table.selectionModel().selectedRows()
            if selected:
                row = selected[0].row()
        if row < 0 and table.rowCount() > 0:
            row = 0
        return row

    def context_menu_for_table(
        self, table: QTableWidget, row: int = -1, column: int = -1
    ) -> QMenu:
        """Build the copy/export/locate context menu for a results table."""
        if row < 0:
            row = self._default_context_row(table)
        if column < 0:
            column = max(0, table.currentColumn())
        menu = QMenu(self)
        copy_cell_action = menu.addAction("Copy Cell")
        copy_row_action = menu.addAction("Copy Row (TSV)")
        export_action = menu.addAction("Export Table to CSV...")
        menu.addSeparator()
        locate_action = menu.addAction("Locate Asset on SLD")
        asset_id = self._table_asset_id(table, row)
        locate_action.setEnabled(asset_id is not None)
        copy_cell_action.setEnabled(row >= 0 and column >= 0)
        copy_row_action.setEnabled(row >= 0)
        copy_cell_action.triggered.connect(
            lambda _checked=False: self.copy_cell(table, row, column)
        )
        copy_row_action.triggered.connect(
            lambda _checked=False: self.copy_row_tsv(table, row)
        )
        export_action.triggered.connect(
            lambda _checked=False: self._prompt_export_table_csv(table)
        )
        locate_action.triggered.connect(
            lambda _checked=False: self.locate_table_row(table, row)
        )
        return menu

    def _show_table_context_menu(self, table: QTableWidget, pos: QPoint) -> None:
        index = table.indexAt(pos)
        row = index.row() if index.isValid() else self._default_context_row(table)
        column = index.column() if index.isValid() else 0
        menu = self.context_menu_for_table(table, row, column)
        menu.exec(table.viewport().mapToGlobal(pos))

    # --------------------------- asset inspector --------------------------- #
    def set_asset_payload(self, payload: dict[str, object]) -> None:
        self.last_asset_payload = payload
        self.current_asset_id = str(payload.get("asset_id", ""))
        self._render_inspector(payload)

    def _render_inspector(self, payload: dict[str, object]) -> None:
        asset_id = str(payload.get("asset_id", ""))
        kind = str(payload.get("kind", "node"))
        asset_type = str(payload.get("asset_type", ""))
        precision = int(self.preferences.decimal_precision)
        voltage_label = (
            "Voltage (kV)" if self.preferences.voltage_unit == "kV" else "Voltage (p.u.)"
        )
        rows: list[list[object]] = [
            ["Asset ID", asset_id],
            ["Kind", kind],
            ["Asset Type", asset_type],
            ["Label", str(payload.get("label", ""))],
            ["Status", str(payload.get("status", ""))],
        ]
        if kind == "node":
            rows.extend(
                [
                    [
                        voltage_label,
                        self._format_voltage(self._as_float(payload.get("voltage_pu"))),
                    ],
                    [
                        "Loading (%)",
                        f"{self._as_float(payload.get('loading_pct')):.{precision}f}",
                    ],
                    ["Observability Tier", str(payload.get("observability_tier", ""))],
                ]
            )
        else:
            rows.extend(
                [
                    ["Edge Type", str(payload.get("edge_type", ""))],
                    ["From Node", str(payload.get("from_node", ""))],
                    ["To Node", str(payload.get("to_node", ""))],
                    ["Is Closed", str(payload.get("is_closed", True))],
                    [
                        "Loading (%)",
                        f"{self._as_float(payload.get('loading_pct')):.{precision}f}",
                    ],
                    ["Reverse Power Flow", str(payload.get("reverse_power_flow", False))],
                    ["Faulted Segment", str(payload.get("is_faulted_segment", False))],
                ]
            )
        details = payload.get("inspector_details")
        if isinstance(details, dict):
            for key in sorted(str(item) for item in details):
                value = details.get(key)
                rows.append([self._detail_key(key), self._format_detail_value(value)])
        set_table_rows(self.inspector_table, rows)
        for row_index in range(self.inspector_table.rowCount()):
            item = self.inspector_table.item(row_index, 0)
            if item is not None:
                font = item.font()
                font.setBold(True)
                item.setFont(font)

    def _detail_key(self, key: str) -> str:
        if self.preferences.temp_unit == "F" and key.endswith("_c"):
            return key[:-2] + "_f"
        if self.preferences.voltage_unit == "kV" and key.endswith("_pu"):
            return key[:-3] + "_kv"
        return key

    @staticmethod
    def _as_float(value: object) -> float:
        if isinstance(value, bool):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        return 0.0

    def _format_detail_value(self, value: object) -> str:
        precision = int(self.preferences.decimal_precision)
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, float):
            return f"{value:.{precision}f}"
        if isinstance(value, (list, tuple)):
            return ", ".join(str(item) for item in value)
        if isinstance(value, dict):
            return ", ".join(f"{key}={val}" for key, val in value.items())
        return str(value)

    # Retained helper for compatibility with existing callers/tests.
    @staticmethod
    def format_detail_value(value: object) -> str:
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, float):
            return f"{value:.5f}"
        if isinstance(value, (list, tuple)):
            return ", ".join(str(item) for item in value)
        if isinstance(value, dict):
            return ", ".join(f"{key}={val}" for key, val in value.items())
        return str(value)
