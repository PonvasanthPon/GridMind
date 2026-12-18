"""ETAP-style left Symbol Palette and Project Explorer dock widgets."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QEnterEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.icons import make_symbol_pixmap
from gridmind.desktop.theme import (
    ACCENT,
    BG_PANEL,
    BORDER,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    mono_font,
)
from gridmind.schemas import DigitalTwinTopologySnapshot

SYMBOL_SPECS: tuple[tuple[str, str], ...] = (
    ("BUS", "Busbar H"),
    ("TRANSFORMER", "2-Wdg Trans"),
    ("SECTIONALIZING_SWITCH", "Breaker"),
    ("TIE_SWITCH", "Tie Switch"),
    ("SUBSTATION", "Utility Grid"),
    ("PV_DER", "Solar PV"),
    ("WIND_DER", "Wind Gen"),
    ("BESS", "BESS"),
    ("CONSUMER_LOAD", "Load"),
    ("METER", "Meter / CT"),
)


class SymbolTile(QWidget):
    """One 2x HiDPI QPainter-drawn IEEE electrical symbol tile with live count."""

    clicked: Signal = Signal(str)

    def __init__(
        self, key: str, title: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.title = title
        self.count = 0
        self.selected = False
        self._hovered = False
        self._icon: QPixmap = make_symbol_pixmap(key, 72, 38)
        self.setFixedSize(88, 72)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip(f"{title} — click to highlight matching assets")

    def set_count(self, count: int) -> None:
        self.count = count
        self.update()

    def set_selected(self, selected: bool) -> None:
        self.selected = selected
        self.update()

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        if self.selected:
            painter.setPen(QPen(QColor(ACCENT), 2.0))
            painter.setBrush(QBrush(QColor("#E8F1FB")))
        elif self._hovered:
            painter.setPen(QPen(QColor(ACCENT), 1.4))
            painter.setBrush(QBrush(QColor("#F5F9FF")))
        else:
            painter.setPen(QPen(QColor(BORDER), 1.0))
            painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRect(rect)
        painter.drawPixmap(8, 3, self._icon)
        painter.setPen(QPen(QColor(TEXT_PRIMARY)))
        painter.setFont(mono_font(7, bold=self.selected))
        painter.drawText(
            rect.adjusted(2, 43, -2, -2),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
            f"{self.title}\n({self.count})",
        )
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
        super().mousePressEvent(event)


class SymbolPaletteWidget(QWidget):
    """Two-column IEEE electrical symbol palette with live asset counts."""

    symbol_selected: Signal = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tiles: dict[str, SymbolTile] = {}
        self.selected_key: str | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        header = QLabel("IEEE Electrical Symbols")
        header.setStyleSheet(f"color: {TEXT_SECONDARY}; font-weight: 700;")
        layout.addWidget(header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for index, (key, title) in enumerate(SYMBOL_SPECS):
            tile = SymbolTile(key, title)
            tile.clicked.connect(self._on_tile_clicked)
            grid.addWidget(tile, index // 2, index % 2)
            self.tiles[key] = tile
        grid.setRowStretch((len(SYMBOL_SPECS) + 1) // 2, 1)
        scroll.setWidget(host)
        layout.addWidget(scroll, 1)
        footer = QFrame()
        footer.setObjectName("PaletteFooter")
        footer.setStyleSheet(
            f"QFrame#PaletteFooter {{ background-color: {BG_PANEL}; "
            f"border-top: 1px solid {BORDER}; }}"
        )
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(5, 4, 5, 5)
        footer_layout.setSpacing(0)
        self.hint_label = QLabel("Click a symbol to highlight matching assets")
        self.hint_label.setWordWrap(True)
        self.hint_label.setMinimumHeight(28)
        self.hint_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.hint_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        self.hint_label.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 7.5pt; background: transparent;"
        )
        footer_layout.addWidget(self.hint_label)
        footer.setMinimumHeight(36)
        layout.addWidget(footer)

    def _on_tile_clicked(self, key: str) -> None:
        self.selected_key = key
        for tile_key, tile in self.tiles.items():
            tile.set_selected(tile_key == key)
        selected_tile = self.tiles.get(key)
        if selected_tile is not None:
            self.hint_label.setText(
                f"Filter: {selected_tile.title} ({selected_tile.count})"
            )
        self.symbol_selected.emit(key)

    def update_counts(self, snapshot: DigitalTwinTopologySnapshot) -> None:
        node_counts: dict[str, int] = {}
        for node in snapshot.nodes:
            node_counts[node.asset_type] = node_counts.get(node.asset_type, 0) + 1
        edge_counts: dict[str, int] = {}
        for edge in snapshot.edges:
            edge_counts[edge.edge_type] = edge_counts.get(edge.edge_type, 0) + 1
        for key, tile in self.tiles.items():
            if key == "METER":
                count = node_counts.get("CONSUMER_LOAD", 0)
            elif key in node_counts:
                count = node_counts[key]
            else:
                count = edge_counts.get(key, 0)
            tile.set_count(count)


class ProjectExplorerWidget(QWidget):
    """Hierarchical feeder tree synchronized two-way with the CAD diagram."""

    asset_selected: Signal = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: dict[str, QTreeWidgetItem] = {}
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.tree, 1)
        self.hint_label = QLabel("Feeder → Substation → Assets (synced)")
        self.hint_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 7.5pt;")
        layout.addWidget(self.hint_label)

    def populate(self, snapshot: DigitalTwinTopologySnapshot) -> None:
        self._updating = True
        try:
            self.tree.clear()
            self._items.clear()
            feeder_label = (
                "IEEE 123-Bus Feeder"
                if snapshot.feeder_id == "ieee123"
                else "IEEE 13-Bus Feeder"
            )
            root = QTreeWidgetItem([feeder_label])
            self.tree.addTopLevelItem(root)
            categories: dict[str, QTreeWidgetItem] = {}
            groups: tuple[tuple[str, str], ...] = (
                ("substation", "Substation"),
                ("transformer", "Transformers"),
                ("bus", "Buses"),
                ("switch", "Switches"),
                ("der", "PV / Wind / BESS"),
                ("load", "Loads"),
            )
            for group_key, title in groups:
                item = QTreeWidgetItem([title])
                categories[group_key] = item
                root.addChild(item)
            for node in sorted(snapshot.nodes, key=lambda item: item.node_id):
                if node.asset_type == "SUBSTATION":
                    group_key = "substation"
                elif node.asset_type == "TRANSFORMER":
                    group_key = "transformer"
                elif node.asset_type == "BUS":
                    group_key = "bus"
                elif node.asset_type in ("PV_DER", "WIND_DER", "BESS"):
                    group_key = "der"
                else:
                    group_key = "load"
                text = node.label or node.node_id
                child = QTreeWidgetItem(
                    [f"{text}  [{node.voltage_pu:.3f} pu]"]
                )
                child.setData(0, Qt.ItemDataRole.UserRole, node.node_id)
                categories[group_key].addChild(child)
                self._items[node.node_id] = child
            for edge in sorted(snapshot.edges, key=lambda item: item.edge_id):
                if edge.edge_type not in ("SECTIONALIZING_SWITCH", "TIE_SWITCH"):
                    continue
                child = QTreeWidgetItem([edge.label or edge.edge_id])
                child.setData(0, Qt.ItemDataRole.UserRole, edge.edge_id)
                categories["switch"].addChild(child)
                self._items[edge.edge_id] = child
            for group_key, title in groups:
                item = categories[group_key]
                item.setText(0, f"{title} ({item.childCount()})")
                item.setExpanded(group_key in ("transformer", "substation"))
            root.setExpanded(True)
        finally:
            self._updating = False

    def _on_item_clicked(
        self, item: QTreeWidgetItem, column: int
    ) -> None:
        del column
        if self._updating:
            return
        asset_id = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(asset_id, str) and asset_id:
            self.asset_selected.emit(asset_id)

    def select_asset(self, asset_id: str) -> bool:
        item = self._items.get(asset_id)
        if item is None:
            return False
        self._updating = True
        try:
            self.tree.setCurrentItem(item)
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
            item.setSelected(True)
            self.tree.scrollToItem(item)
        finally:
            self._updating = False
        return True
