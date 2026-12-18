"""Bottom tabbed ETAP spreadsheet Study Results panel."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QFrame,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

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


class StudyResultsPanel(QWidget):
    """Six-tab spreadsheet: buses, branches, DER, decisions, alarms, inspector."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.last_bundle: DesktopStateBundle | None = None
        self.current_asset_id: str | None = None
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

        self.alarms_table = QTableWidget()
        configure_table(
            self.alarms_table,
            ["Time", "Severity", "Module", "Asset", "Summary"],
        )
        self._style_spreadsheet(self.alarms_table)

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
        self.tabs.addTab(self.generation_table, "Generation & Storage")
        self.tabs.addTab(self.decisions_table, "Cross-Module Decisions")
        self.alarms_tab_index = self.tabs.addTab(
            self.alarms_table, "Alarms && Warnings (0)"
        )
        self.inspector_tab_index = self.tabs.addTab(
            self.inspector_table, "Asset Inspector"
        )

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
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index).startswith(title):
                self.tabs.setCurrentIndex(index)
                return True
        return False

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        self.last_bundle = bundle
        self._update_bus_results(bundle)
        self._update_branch_results(bundle)
        self._update_generation_results(bundle)
        self._update_decisions(bundle)
        self._update_alarms(bundle)

    @staticmethod
    def _phase_voltage_text(details: dict[str, object], phase: str) -> str:
        phase_map = details.get("phase_voltages_pu")
        if not isinstance(phase_map, dict):
            return "—"
        raw = phase_map.get(phase)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return f"{float(raw):.3f}"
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
        for node in nodes:
            details = node.inspector_details
            voltage = float(node.voltage_pu)
            loading = float(node.loading_pct)
            temp_value = details.get("hot_spot_c")
            temp = (
                f"{float(temp_value):.1f}"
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
            if status.startswith("Overloaded") or status == "Critical":
                self._tint_row(
                    self.bus_table, row_index, CRITICAL_BG, CRITICAL_TEXT
                )
            elif status.startswith("Caution"):
                self._tint_row(
                    self.bus_table, row_index, CAUTION_BG, CAUTION_TEXT
                )
        self._configure_bus_columns()

    def _update_branch_results(self, bundle: DesktopStateBundle) -> None:
        rows: list[list[object]] = []
        severities: list[str] = []
        assets = (
            list(bundle.fleet.assets) if bundle.fleet is not None else []
        )
        for risk in sorted(assets, key=lambda item: item.asset_id):
            loading = float(risk.load_factor_k) * 100.0
            rows.append(
                [
                    risk.asset_id,
                    "Transformer",
                    f"{loading:.1f}",
                    f"{risk.hot_spot_c:.1f}",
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
        self._configure_branch_columns()

    def _update_generation_results(self, bundle: DesktopStateBundle) -> None:
        status = bundle.microgrid_status
        rows: list[list[object]] = []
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
        set_table_rows(self.generation_table, rows)
        self.generation_table.resizeColumnsToContents()
        self.generation_table.horizontalHeader().setStretchLastSection(True)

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

    def _update_alarms(self, bundle: DesktopStateBundle) -> None:
        alerts = sorted(
            bundle.alerts, key=lambda item: item.timestamp_utc, reverse=True
        )
        rows = [
            [
                format_timestamp(alert.timestamp_utc),
                alert.severity.value,
                alert.source_module.value,
                alert.asset_id,
                alert.summary,
            ]
            for alert in alerts
        ]
        if not rows:
            rows = [["--:--:--", "INFO", "SYSTEM", bundle.feeder_id, "No active alarms"]]
        set_table_rows(self.alarms_table, rows)
        for row_index, alert in enumerate(alerts):
            color = severity_color(alert.severity.value)
            for column in range(self.alarms_table.columnCount()):
                item = self.alarms_table.item(row_index, column)
                if item is not None:
                    item.setToolTip(alert.summary)
                    if column == 1:
                        item.setForeground(QBrush(QColor(color)))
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
        self.tabs.setTabText(
            self.alarms_tab_index, f"Alarms && Warnings ({len(alerts)})"
        )

    def set_asset_payload(self, payload: dict[str, object]) -> None:
        asset_id = str(payload.get("asset_id", ""))
        kind = str(payload.get("kind", "node"))
        asset_type = str(payload.get("asset_type", ""))
        self.current_asset_id = asset_id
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
                    ["Voltage (p.u.)", f"{self._as_float(payload.get('voltage_pu')):.5f}"],
                    ["Loading (%)", f"{self._as_float(payload.get('loading_pct')):.3f}"],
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
                    ["Loading (%)", f"{self._as_float(payload.get('loading_pct')):.3f}"],
                    ["Reverse Power Flow", str(payload.get("reverse_power_flow", False))],
                    ["Faulted Segment", str(payload.get("is_faulted_segment", False))],
                ]
            )
        details = payload.get("inspector_details")
        if isinstance(details, dict):
            for key, value in sorted(details.items()):
                rows.append([str(key), self._format_detail_value(value)])
        set_table_rows(self.inspector_table, rows)
        for row_index in range(self.inspector_table.rowCount()):
            item = self.inspector_table.item(row_index, 0)
            if item is not None:
                font = item.font()
                font.setBold(True)
                item.setFont(font)

    @staticmethod
    def _as_float(value: object) -> float:
        if isinstance(value, bool):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        return 0.0

    @staticmethod
    def _format_detail_value(value: object) -> str:
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, float):
            return f"{value:.5f}"
        if isinstance(value, (list, tuple)):
            return ", ".join(str(item) for item in value)
        if isinstance(value, dict):
            return ", ".join(f"{key}={val}" for key, val in value.items())
        return str(value)
