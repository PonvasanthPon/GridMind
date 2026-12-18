"""Global Find Equipment / Bus / Alert dialog (``Ctrl+F``).

Fast case-insensitive substring search across every live SLD node, branch,
switch and active alarm.  Activating a result selects and zooms to the asset
on the One-Line Diagram and populates the Asset Inspector.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.theme import (
    ACCENT,
    BORDER,
    TEXT_SECONDARY,
    mono_font,
)
from gridmind.schemas import (
    DigitalTwinEdge,
    DigitalTwinNode,
    DigitalTwinTopologySnapshot,
    EcrioAlertEnvelope,
)

SEARCH_CATEGORIES: tuple[str, ...] = (
    "All",
    "Buses",
    "Transformers & Regulators",
    "DER / Storage",
    "Loads",
    "Switches",
    "Alarms",
)


@dataclass(frozen=True)
class SearchEntry:
    """One searchable asset, branch or alarm result."""

    asset_id: str
    category: str
    title: str
    summary: str
    status: str
    search_text: str
    alarm_id: str = ""


def _node_category(asset_type: str) -> str:
    if asset_type in ("BUS", "SUBSTATION"):
        return "Buses"
    if asset_type == "TRANSFORMER":
        return "Transformers & Regulators"
    if asset_type in ("PV_DER", "WIND_DER", "BESS"):
        return "DER / Storage"
    if asset_type == "CONSUMER_LOAD":
        return "Loads"
    return "Buses"


def _collect_entries(
    topology: DigitalTwinTopologySnapshot | None,
    alerts: Sequence[EcrioAlertEnvelope],
) -> list[SearchEntry]:
    entries: list[SearchEntry] = []
    seen_node_ids: set[str] = set()
    if topology is not None:
        for node in topology.nodes:
            _append_node(entries, seen_node_ids, node)
        for edge in topology.edges:
            entries.append(_edge_entry(edge))
    for alert in alerts:
        detail_text = " ".join(
            [
                alert.alert_id,
                alert.asset_id,
                alert.summary,
                alert.severity.value,
                alert.source_module.value,
                alert.mobile_card.headline,
            ]
        )
        entries.append(
            SearchEntry(
                asset_id=alert.asset_id,
                category="Alarms",
                title=alert.asset_id,
                summary=f"[{alert.severity.value}] {alert.alert_id}: {alert.summary}",
                status="ALARM",
                search_text=detail_text.lower(),
                alarm_id=alert.alert_id,
            )
        )
    return entries


def _append_node(
    entries: list[SearchEntry], seen_node_ids: set[str], node: DigitalTwinNode
) -> None:
    if node.node_id in seen_node_ids:
        return
    seen_node_ids.add(node.node_id)
    details_text = " ".join(
        f"{key}={value}" for key, value in node.inspector_details.items()
    )
    search_text = " ".join(
        [
            node.node_id,
            node.label,
            node.asset_type,
            node.status,
            details_text,
        ]
    ).lower()
    entries.append(
        SearchEntry(
            asset_id=node.node_id,
            category=_node_category(node.asset_type),
            title=node.label or node.node_id,
            summary=(
                f"{node.asset_type} · {node.voltage_pu:.3f} p.u. · "
                f"{node.loading_pct:.1f}%"
            ),
            status=node.status,
            search_text=search_text,
        )
    )


def _edge_entry(edge: DigitalTwinEdge) -> SearchEntry:
    category = (
        "Switches"
        if edge.edge_type in ("SECTIONALIZING_SWITCH", "TIE_SWITCH")
        else "Branches"
    )
    search_text = " ".join(
        [
            edge.edge_id,
            edge.label,
            edge.edge_type,
            edge.from_node,
            edge.to_node,
            "closed" if edge.is_closed else "open",
            "faulted" if edge.is_faulted_segment else "normal",
        ]
    ).lower()
    return SearchEntry(
        asset_id=edge.edge_id,
        category=category,
        title=edge.label or edge.edge_id,
        summary=(
            f"{edge.edge_type} · {edge.from_node} → {edge.to_node} · "
            f"{edge.loading_pct:.1f}%"
        ),
        status="FAULTED" if edge.is_faulted_segment else "NORMAL",
        search_text=search_text,
    )


def filter_entries(
    entries: Sequence[SearchEntry],
    *,
    query: str,
    category: str,
    status_filter: str = "All",
) -> list[SearchEntry]:
    """Return deterministic filtered search results."""
    needle = query.strip().lower()
    status_key = status_filter.strip().upper()
    filtered: list[SearchEntry] = []
    for entry in entries:
        if category != "All":
            if category == "Alarms":
                if entry.category != "Alarms":
                    continue
            elif entry.category != category:
                continue
        if status_key != "ALL" and entry.status.upper() != status_key:
            continue
        if needle and needle not in entry.search_text:
            continue
        filtered.append(entry)
    return filtered


class AssetSearchDialog(QDialog):
    """Non-blocking-capable global asset and alarm search dialog."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        topology: DigitalTwinTopologySnapshot | None = None,
        alerts: Sequence[EcrioAlertEnvelope] = (),
        on_select: Callable[[str], object] | None = None,
        initial_category: str = "All",
        initial_query: str = "",
        initial_status: str = "All",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Find Equipment / Bus / Alert")
        self.resize(720, 460)
        self._entries = _collect_entries(topology, alerts)
        self._visible_entries: list[SearchEntry] = []
        self._on_select = on_select
        self.selected_asset_id: str | None = None
        self.last_selected_entry: SearchEntry | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        search_row = QHBoxLayout()
        self.query_edit = QLineEdit(initial_query)
        self.query_edit.setPlaceholderText(
            "Search buses, transformers, DER/BESS, loads, switches or alarms…"
        )
        self.query_edit.setClearButtonEnabled(True)
        self.query_edit.setFont(mono_font(9))
        search_row.addWidget(self.query_edit, 1)
        search_row.addWidget(QLabel("Category:"))
        self.category_combo = QComboBox()
        self.category_combo.addItems(list(SEARCH_CATEGORIES))
        if initial_category in SEARCH_CATEGORIES:
            self.category_combo.setCurrentText(initial_category)
        search_row.addWidget(self.category_combo)
        search_row.addWidget(QLabel("Condition:"))
        self.status_combo = QComboBox()
        self.status_combo.addItems(
            ["All", "NORMAL", "WARNING", "CRITICAL", "FAULTED", "OFFLINE", "ALARM"]
        )
        if initial_status in [
            self.status_combo.itemText(index)
            for index in range(self.status_combo.count())
        ]:
            self.status_combo.setCurrentText(initial_status)
        search_row.addWidget(self.status_combo)
        layout.addLayout(search_row)

        self.results_table = QTableWidget()
        self.results_table.setColumnCount(4)
        self.results_table.setHorizontalHeaderLabels(
            ["Result ID", "Category", "Label / Summary", "Status"]
        )
        self.results_table.setAlternatingRowColors(True)
        self.results_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.results_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.results_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.results_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.results_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.results_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.results_table.setStyleSheet(
            f"QTableWidget {{ background-color: #F8FAFC; "
            f"alternate-background-color: #FFFFFF; gridline-color: {BORDER}; }}"
        )
        layout.addWidget(self.results_table, 1)

        footer = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setFont(mono_font(8))
        self.count_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        footer.addWidget(self.count_label, 1)
        self.activate_button = QPushButton("Locate on SLD")
        self.activate_button.setProperty("accent", "true")
        self.close_button = QPushButton("Close")
        footer.addWidget(self.activate_button)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

        self.query_edit.textChanged.connect(self.refresh_results)
        self.query_edit.returnPressed.connect(self.activate_current)
        self.category_combo.currentIndexChanged.connect(self.refresh_results)
        self.status_combo.currentIndexChanged.connect(self.refresh_results)
        self.results_table.doubleClicked.connect(
            lambda _index: self.activate_current()
        )
        self.results_table.itemActivated.connect(
            lambda _item: self.activate_current()
        )
        self.activate_button.clicked.connect(self.activate_current)
        self.close_button.clicked.connect(self.reject)
        self.refresh_results()

    @property
    def entries(self) -> list[SearchEntry]:
        return list(self._entries)

    @property
    def visible_entries(self) -> list[SearchEntry]:
        return list(self._visible_entries)

    @property
    def result_count(self) -> int:
        return len(self._visible_entries)

    def update_sources(
        self,
        topology: DigitalTwinTopologySnapshot | None,
        alerts: Sequence[EcrioAlertEnvelope],
    ) -> None:
        """Replace data sources and re-run the current filter."""
        self._entries = _collect_entries(topology, alerts)
        self.refresh_results()

    def refresh_results(self, *_args: object) -> None:
        category = self.category_combo.currentText()
        filtered = filter_entries(
            self._entries,
            query=self.query_edit.text(),
            category=category,
            status_filter=self.status_combo.currentText(),
        )
        self._visible_entries = filtered
        self.results_table.setRowCount(len(filtered))
        for row, entry in enumerate(filtered):
            values = (entry.title, entry.category, entry.summary, entry.status)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, entry.asset_id)
                if column == 0:
                    item.setFont(mono_font(9, bold=True))
                if column == 1 and entry.category == "Alarms":
                    item.setForeground(QBrush(QColor(ACCENT)))
                if column == 3 and entry.status in ("FAULTED", "CRITICAL"):
                    item.setForeground(QBrush(QColor("#B91C1C")))
                self.results_table.setItem(row, column, item)
        if filtered:
            self.results_table.selectRow(0)
        self.count_label.setText(
            f"{len(filtered)} of {len(self._entries)} matching assets / branches / "
            "alarms · Enter or double-click to locate on the SLD"
        )
        self.activate_button.setEnabled(bool(filtered))

    def current_entry(self) -> SearchEntry | None:
        row = self.results_table.currentRow()
        if row < 0:
            selected = self.results_table.selectionModel().selectedRows()
            if selected:
                row = selected[0].row()
        if 0 <= row < len(self._visible_entries):
            return self._visible_entries[row]
        if self._visible_entries:
            return self._visible_entries[0]
        return None

    def activate_row(self, row: int) -> bool:
        """Select the result in ``row`` and activate it."""
        if not 0 <= row < len(self._visible_entries):
            return False
        entry = self._visible_entries[row]
        self.results_table.selectRow(row)
        self.selected_asset_id = entry.asset_id
        self.last_selected_entry = entry
        if self._on_select is not None:
            self._on_select(entry.asset_id)
        self.accept()
        return True

    def activate_current(self) -> bool:
        """Activate current/first filtered result (Enter / double-click)."""
        row = self.results_table.currentRow()
        if row < 0:
            row = 0
        return self.activate_row(row)
