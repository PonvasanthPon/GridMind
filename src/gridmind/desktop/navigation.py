"""Classic ETAP Light CAD workspace navigation sidebar."""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.theme import ACCENT, BORDER, TEXT_PRIMARY, TEXT_SECONDARY, mono_font

NAV_DESTINATIONS: Final[tuple[tuple[str, str, str], ...]] = (
    ("overview", "1. Overview", "Operations dashboard & KPI command center"),
    ("digital_twin", "2. Grid Digital Twin", "Interactive single-line diagram"),
    ("asset_explorer", "3. Asset Explorer", "Feeder → substation → equipment tree"),
    ("transformer", "4. Transformer Intelligence", "M1 C57.91 thermal & ONNX risk"),
    ("fault", "5. Fault Intelligence", "M2 detection, localization & FLISR"),
    ("renewable", "6. Renewable Energy Management", "M3 solar/BESS forecasting & MILP"),
    ("visibility", "7. Grid Visibility", "M4 WLS state estimation & observability"),
    ("energy_loss", "8. Energy Loss Intelligence", "M5 energy accounting & NTL audit"),
    ("scenario_lab", "9. Scenario Laboratory", "Eight reversible disturbance injectors"),
    ("simulation_results", "10. Simulation Results", "Bottom study data grids & exports"),
    ("alarms", "11. Event and Alert Centre", "Alerts, severity filters & lifecycle"),
    ("reports", "12. Reports and Analytics", "CSV / JSON / PDF / PNG report centre"),
    ("datasets", "13. Dataset Manager", "Import, validate & export local datasets"),
    ("ai_models", "14. AI Model Manager", "8 ONNX models, SHA-256 & smoke tests"),
    ("settings", "15. System Configuration", "Preferences, diagnostics & integration"),
)

DESTINATION_KEYS: Final[tuple[str, ...]] = tuple(
    key for key, _label, _subtitle in NAV_DESTINATIONS
)


class NavigationSidebar(QWidget):
    """Vertical navigation list linking all fifteen GRIDMIND workspaces."""

    destination_selected: Signal = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavigationSidebar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        header = QLabel("GRIDMIND Workspace Navigator")
        header.setFont(mono_font(8, bold=True))
        header.setStyleSheet(f"color: {ACCENT}; font-weight: 700;")
        layout.addWidget(header)
        self.list_widget = QListWidget()
        self.list_widget.setObjectName("NavigationList")
        self.list_widget.setAlternatingRowColors(True)
        self.list_widget.setUniformItemSizes(False)
        self.list_widget.setStyleSheet(
            f"QListWidget {{ background-color: #FFFFFF; border: 1px solid {BORDER}; "
            f"color: {TEXT_PRIMARY}; font-size: 8.5pt; outline: 0; }}"
            f"QListWidget::item {{ padding: 6px 4px; border-bottom: 1px solid #EDF1F6; }}"
            f"QListWidget::item:selected {{ background-color: #DCE8F8; color: #0F172A; "
            f"border-left: 3px solid {ACCENT}; font-weight: 700; }}"
            f"QListWidget::item:hover {{ background-color: #EEF4FC; }}"
        )
        self._items: dict[str, QListWidgetItem] = {}
        for key, label, subtitle in NAV_DESTINATIONS:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(subtitle)
            font = QFont("DejaVu Sans", 8)
            font.setBold(key == "overview")
            item.setFont(font)
            self.list_widget.addItem(item)
            self._items[key] = item
        layout.addWidget(self.list_widget, 1)
        self.hint_label = QLabel(
            "Select any workspace to navigate. Engineering CAD SLD remains the "
            "primary digital-twin canvas."
        )
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 7.5pt;")
        layout.addWidget(self.hint_label)
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        self.list_widget.itemActivated.connect(self._on_item_clicked)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(key, str):
            self.destination_selected.emit(key)

    def select_destination(self, key: str) -> bool:
        item = self._items.get(key)
        if item is None:
            return False
        self.list_widget.setCurrentItem(item)
        self.list_widget.scrollToItem(item)
        return True

    def trigger_destination(self, key: str) -> bool:
        item = self._items.get(key)
        if item is None:
            return False
        self.list_widget.setCurrentItem(item)
        self.destination_selected.emit(key)
        return True

    def destination_keys(self) -> list[str]:
        return list(DESTINATION_KEYS)

    def destination_text(self, key: str) -> str:
        item = self._items.get(key)
        return item.text() if item is not None else ""
