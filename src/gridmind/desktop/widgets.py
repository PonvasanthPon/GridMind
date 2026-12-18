"""Reusable native Qt 6 widgets for the GRIDMIND Desktop workstation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.theme import (
    ACCENT,
    BG_CANVAS,
    BG_CARD,
    BORDER,
    FAULT_CRITICAL,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    TEXT_SLATE,
    WARNING_RANGE_A,
    mono_font,
    severity_color,
    status_color,
    ui_font,
)
from gridmind.schemas import EcrioAlertEnvelope


class KpiCard(QFrame):
    """Compact industrial KPI card with monospace live value and status accent."""

    ACCENT_BAR_WIDTH = 3

    def __init__(
        self,
        title: str,
        *,
        unit: str = "",
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setFixedHeight(56)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.accent_color = ACCENT
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 3, 10, 3)
        layout.setSpacing(0)
        self.title_label = QLabel(title.upper())
        self.title_label.setProperty("role", "cardTitle")
        self.title_label.setStyleSheet(
            "color: #475569; font-size: 7.5pt; font-weight: 700; "
            "background: transparent;"
        )
        layout.addWidget(self.title_label)
        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, 0, 0, 0)
        value_row.setSpacing(4)
        self.value_label = QLabel("—")
        self.value_label.setProperty("role", "monoValue")
        self.value_label.setFont(mono_font(13, bold=True))
        self.value_label.setStyleSheet(
            "color: #1E293B; font-size: 13pt; font-weight: 700; "
            "background: transparent;"
        )
        value_row.addWidget(self.value_label)
        self.unit_label = QLabel(unit)
        self.unit_label.setProperty("role", "subtitle")
        self.unit_label.setFont(mono_font(8))
        self.unit_label.setStyleSheet(
            "color: #475569; font-size: 8pt; background: transparent;"
        )
        value_row.addWidget(self.unit_label)
        value_row.addStretch(1)
        layout.addLayout(value_row)
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setProperty("role", "subtitle")
        self.subtitle_label.setStyleSheet(
            "color: #64748B; font-size: 7.5pt; background: transparent;"
        )
        layout.addWidget(self.subtitle_label)

    @staticmethod
    def _normalize_accent(color: str | None) -> str:
        if color in ("#2E7D32", status_color("NORMAL")):
            return "#2E7D32"
        if color in ("#D97706", "#B45309", WARNING_RANGE_A):
            return "#D97706"
        if color in ("#C62828", "#B91C1C", "#DC2626", FAULT_CRITICAL):
            return "#C62828"
        return ACCENT

    def set_accent_color(self, color: str | None) -> None:
        normalized = self._normalize_accent(color)
        if normalized != self.accent_color:
            self.accent_color = normalized
            self.update()

    def set_value(
        self,
        value: str,
        *,
        subtitle: str | None = None,
        color: str | None = None,
    ) -> None:
        """Update the primary monospace value and optional subtitle."""
        self.value_label.setText(value)
        if color is not None:
            self.value_label.setStyleSheet(
                f"color: {color}; font-size: 13pt; font-weight: 700; "
                "background: transparent;"
            )
            self.set_accent_color(color)
        if subtitle is not None:
            self.subtitle_label.setText(subtitle)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.fillRect(
            self.ACCENT_BAR_WIDTH + 1,
            1,
            self.ACCENT_BAR_WIDTH,
            max(0, self.height() - 2),
            QColor(self.accent_color),
        )
        painter.end()


class PillLabel(QLabel):
    """Rounded status pill / LED label."""

    def __init__(
        self,
        text: str = "",
        *,
        color: str = ACCENT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.setProperty("role", "badge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_state(text, color)

    def set_state(self, text: str, color: str) -> None:
        """Set the pill text and tint its border/background from ``color``."""
        self.setText(text)
        tint = QColor(color)
        base = QColor(BG_CARD)
        mix = 0.20
        red = int(base.red() * (1.0 - mix) + tint.red() * mix)
        green = int(base.green() * (1.0 - mix) + tint.green() * mix)
        blue = int(base.blue() * (1.0 - mix) + tint.blue() * mix)
        self.setStyleSheet(
            f"QLabel {{ color: {color}; border: 1px solid {color}; "
            f"background-color: rgb({red}, {green}, {blue}); border-radius: 9px; "
            "padding: 3px 10px; font-weight: 700; }"
        )


class AlarmTickerBar(QFrame):
    """Compact 30px nominal status bar that expands for active alarms."""

    MAX_ROWS = 3
    NOMINAL_TEXT = (
        "System Nominal — 0 Active Alarms · 8/8 ONNX Active · "
        "Audit-Only NTL · Human-in-the-Loop FLISR"
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopTicker")
        self.setFixedHeight(30)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 2, 10, 2)
        layout.setSpacing(0)
        header = QHBoxLayout()
        header.setSpacing(6)
        self.status_dot = QLabel("●")
        self.status_dot.setFont(mono_font(10, bold=True))
        self.status_dot.setStyleSheet(
            f"color: {status_color('NORMAL')}; font-size: 10pt;"
        )
        header.addWidget(self.status_dot)
        self.summary_label = QLabel(self.NOMINAL_TEXT)
        self.summary_label.setProperty("role", "mono")
        self.summary_label.setFont(mono_font(8, bold=True))
        self.summary_label.setStyleSheet(
            f"color: {status_color('NORMAL')}; font-weight: 700;"
        )
        header.addWidget(self.summary_label, 1)
        self.count_label = QLabel("0 active alarms")
        self.count_label.setProperty("role", "mono")
        self.count_label.setFont(mono_font(8))
        self.count_label.setVisible(False)
        header.addWidget(self.count_label)
        layout.addLayout(header)

        self.rows_container = QWidget()
        rows_layout = QVBoxLayout(self.rows_container)
        rows_layout.setContentsMargins(16, 0, 0, 0)
        rows_layout.setSpacing(0)
        self.rows: list[QLabel] = []
        for _ in range(self.MAX_ROWS):
            row = QLabel("")
            row.setProperty("role", "mono")
            row.setFont(mono_font(8))
            row.setStyleSheet(f"color: {TEXT_SECONDARY};")
            row.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            row.setWordWrap(True)
            row.setVisible(False)
            rows_layout.addWidget(row)
            self.rows.append(row)
        self.rows_container.setVisible(False)
        layout.addWidget(self.rows_container)
        self.active_alarm_texts: list[str] = []

    def set_alerts(self, alerts: Sequence[EcrioAlertEnvelope]) -> None:
        """Collapse to a 30px nominal bar or expand top 3 active alarms."""
        ordered = sorted(
            alerts,
            key=lambda item: item.timestamp_utc,
            reverse=True,
        )
        self.count_label.setText(f"{len(alerts)} active alarms")
        self.active_alarm_texts = []
        if not ordered:
            self.summary_label.setText(self.NOMINAL_TEXT)
            self.summary_label.setStyleSheet(
                f"color: {status_color('NORMAL')}; font-weight: 700;"
            )
            self.status_dot.setStyleSheet(
                f"color: {status_color('NORMAL')}; font-size: 10pt;"
            )
            for row in self.rows:
                row.setText("")
                row.setVisible(False)
            self.rows_container.setVisible(False)
            self.setFixedHeight(30)
            return
        critical = any(
            alert.severity.value == "CRITICAL" for alert in ordered
        )
        dot_color = FAULT_CRITICAL if critical else WARNING_RANGE_A
        self.status_dot.setStyleSheet(
            f"color: {dot_color}; font-size: 10pt;"
        )
        self.summary_label.setText(
            f"{len(ordered)} ACTIVE ALARMS · 8/8 ONNX Active · "
            "Audit-Only NTL · Human-in-the-Loop FLISR"
        )
        self.summary_label.setStyleSheet(
            f"color: {dot_color}; font-weight: 700;"
        )
        visible_count = min(len(ordered), self.MAX_ROWS)
        for index, row in enumerate(self.rows):
            if index >= visible_count:
                row.setText("")
                row.setVisible(False)
                continue
            alert = ordered[index]
            stamp = alert.timestamp_utc.strftime("%H:%M:%S")
            text = (
                f"[{alert.severity.value}] {stamp} · "
                f"{alert.source_module.value} · {alert.asset_id} — "
                f"{alert.summary}"
            )
            color = severity_color(alert.severity.value)
            row.setText(text)
            row.setStyleSheet(f"color: {color}; font-weight: 600;")
            row.setVisible(True)
            self.active_alarm_texts.append(text)
        self.rows_container.setVisible(True)
        self.setFixedHeight(30 + visible_count * 30)


class BusLabelAxisItem(pg.AxisItem):
    """Bottom axis with real bus-ID tick labels rotated cleanly for CAD plots."""

    def __init__(self, tick_angle: float = -35.0) -> None:
        cast(Any, super()).__init__(orientation="bottom")
        self._tick_angle = float(tick_angle)
        self._bus_labels: dict[int, str] = {}
        cast(Any, self).setHeight(48)

    def set_bus_labels(self, labels: dict[int, str]) -> None:
        self._bus_labels = dict(labels)
        cast(Any, self).picture = None
        cast(Any, self).update()

    def tickStrings(  # noqa: N802
        self, values: list[float], scale: float, spacing: float
    ) -> list[str]:
        if self._bus_labels:
            result: list[str] = []
            for value in values:
                key = round(value * scale)
                result.append(self._bus_labels.get(key, str(key)))
            return result
        return cast(
            list[str],
            cast(Any, super()).tickStrings(values, scale, spacing),
        )

    def drawPicture(  # noqa: N802
        self, p: Any, axis_spec: Any, tick_specs: Any, text_specs: Any
    ) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        pen, p1, p2 = axis_spec
        p.setPen(pen)
        p.drawLine(p1, p2)
        for tick_pen, t1, t2 in tick_specs:
            p.setPen(tick_pen)
            p.drawLine(t1, t2)
        self_any = cast(Any, self)
        style = self_any.style
        if style["tickFont"] is not None:
            p.setFont(style["tickFont"])
        p.setPen(self_any.textPen())
        for rect, _flags, text in text_specs:
            p.save()
            p.translate(rect.center().x(), rect.top() + 1.0)
            p.rotate(self._tick_angle)
            rotated = QRectF(
                -rect.width(),
                -rect.height() / 2.0,
                rect.width() * 2.0,
                rect.height(),
            )
            p.drawText(
                rotated,
                int(
                    Qt.AlignmentFlag.AlignHCenter
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                text,
            )
            p.restore()


@dataclass(frozen=True)
class LegendEntry:
    """One legend swatch and label rendered in the dedicated legend bar."""

    label: str
    color: str
    dashed: bool = False


class LegendSwatch(QWidget):
    """Crisp 2px colored line / dashed line swatch for an engineering chart."""

    def __init__(
        self,
        color: str,
        dashed: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._color = color
        self._dashed = dashed
        self.setFixedSize(20, 10)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(self._color), 2.0)
        if self._dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        center_y = self.height() / 2.0
        painter.drawLine(2, int(center_y), self.width() - 2, int(center_y))
        painter.end()


class PlotLegendBar(QWidget):
    """Compact single-row widget legend strip outside the plot data area."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PlotLegendBar")
        self.setFixedHeight(22)
        self.entries: list[LegendEntry] = []
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(4, 0, 4, 0)
        self._layout.setSpacing(8)
        self._layout.addStretch(1)
        self.setVisible(False)

    def clear_entries(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.entries = []
        self._layout.addStretch(1)
        self.setVisible(False)

    def set_entries(self, entries: Sequence[LegendEntry]) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.entries = list(entries)
        legend_font = ui_font(8)
        legend_font.setPointSizeF(8.5)
        for entry in self.entries:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(4)
            row_layout.addWidget(LegendSwatch(entry.color, entry.dashed))
            label = QLabel(entry.label)
            label.setFont(legend_font)
            label.setStyleSheet(
                f"color: {TEXT_SLATE}; background: transparent;"
            )
            label.setFixedWidth(label.sizeHint().width())
            row_layout.addWidget(label)
            self._layout.addWidget(row)
        self._layout.addStretch(1)
        self.setVisible(bool(self.entries))

    def labels(self) -> list[str]:
        return [entry.label for entry in self.entries]


_PLOT_CONTAINERS: dict[int, EngineeringPlot] = {}


def plot_container_for(plot_item: pg.PlotItem) -> EngineeringPlot | None:
    """Return the EngineeringPlot wrapper that owns a PlotItem, if any."""
    return _PLOT_CONTAINERS.get(id(plot_item))


class EngineeringPlot(QWidget):
    """Chart title + dedicated legend bar + white borderless-grid PlotWidget."""

    def __init__(
        self,
        *,
        title: str = "",
        left_label: str = "",
        bottom_label: str = "",
        min_height: int = 220,
        rotate_bottom_ticks: float | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(2)
        self.title_label = QLabel("")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.title_label.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: 10pt; font-weight: 700; "
            "background: transparent;"
        )
        self._layout.addWidget(self.title_label)
        self.legend_bar = PlotLegendBar()
        self._layout.addWidget(self.legend_bar)
        if rotate_bottom_ticks is not None:
            widget = pg.PlotWidget(
                background=BG_CANVAS,
                axisItems={"bottom": BusLabelAxisItem(rotate_bottom_ticks)},
            )
        else:
            widget = pg.PlotWidget(background=BG_CANVAS)
        self.plot_widget = widget
        self.plot_widget.setObjectName("EngineeringPlotWidget")
        self.plot_widget.setMinimumHeight(min_height)
        self.plot_widget.setMenuEnabled(False)
        self.plot_widget.hideButtons()
        self.plot_widget.setStyleSheet(
            "QGraphicsView#EngineeringPlotWidget { background-color: #FFFFFF; "
            "border: 1px solid #CBD5E1; }"
        )
        self._layout.addWidget(self.plot_widget, 1)
        self._plot_item = widget.getPlotItem()
        self._plot_item.showGrid(x=True, y=True, alpha=0.22)
        cast(Any, self._plot_item.getViewBox()).setDefaultPadding(0.12)
        for axis_name in ("left", "bottom"):
            axis = self._plot_item.getAxis(axis_name)
            axis.setPen(pg.mkPen(BORDER))
            axis.setTextPen(pg.mkPen(TEXT_SLATE))
            axis.setStyle(tickFont=mono_font(7))
        if title:
            self.setTitle(title)
        else:
            self.title_label.setVisible(False)
        _PLOT_CONTAINERS[id(self._plot_item)] = self

    def getPlotItem(self) -> pg.PlotItem:  # noqa: N802
        return self._plot_item

    def setTitle(  # noqa: N802
        self,
        title: str,
        *,
        color: str | None = None,
        size: str | None = None,
    ) -> None:
        self.title_label.setText(title)
        color_value = color if color is not None else TEXT_PRIMARY
        size_value = size if size is not None else "10pt"
        self.title_label.setStyleSheet(
            f"color: {color_value}; font-size: {size_value}; font-weight: 700; "
            "background: transparent;"
        )
        self.title_label.setVisible(bool(title))

    def refresh_legend_from_plot(self) -> None:
        entries: list[LegendEntry] = []
        for raw_item in self._plot_item.listDataItems():
            item = cast(Any, raw_item)
            name = item.name()
            if not name:
                continue
            color = ACCENT
            dashed = False
            pen = item.opts.get("pen")
            if pen is not None:
                qpen = pg.mkPen(pen)
                color = qpen.color().name().upper()
                dashed = qpen.style() == Qt.PenStyle.DashLine
            else:
                brush = item.opts.get("symbolBrush")
                if isinstance(brush, QColor):
                    color = brush.name().upper()
                elif isinstance(brush, str):
                    color = QColor(brush).name().upper()
            entries.append(
                LegendEntry(str(name), color, dashed)
            )
        self.legend_bar.set_entries(entries)

    def set_legend(self, entries: Sequence[LegendEntry]) -> None:
        self.legend_bar.set_entries(entries)


def make_plot(
    *,
    title: str = "",
    left_label: str = "",
    bottom_label: str = "",
    legend: bool = False,
    min_height: int = 220,
    rotate_bottom_ticks: float | None = None,
) -> EngineeringPlot:
    """Create a light CAD-styled engineering chart with external legend bar."""
    del legend
    chart = EngineeringPlot(
        title=title,
        left_label=left_label,
        bottom_label=bottom_label,
        min_height=min_height,
        rotate_bottom_ticks=rotate_bottom_ticks,
    )
    plot_item = chart.getPlotItem()
    if left_label:
        plot_item.setLabel("left", left_label, color=TEXT_SECONDARY)
    if bottom_label:
        plot_item.setLabel("bottom", bottom_label, color=TEXT_SECONDARY)
    return chart


def configure_table(table: QTableWidget, headers: Sequence[str]) -> None:
    """Apply consistent light CAD table styling and headers."""
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(
        QHeaderView.ResizeMode.Interactive
    )
    table.horizontalHeader().setStretchLastSection(True)
    table.setShowGrid(True)
    table.setStyleSheet(
        "QTableWidget { background-color: #FFFFFF; "
        "alternate-background-color: #F8FAFC; "
        "gridline-color: #E2E8F0; }"
    )


def set_table_rows(
    table: QTableWidget,
    rows: Sequence[Sequence[object]],
    *,
    colors: dict[int, str] | None = None,
) -> None:
    """Replace all table rows with plain text items."""
    table.setRowCount(0)
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for col_index, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            item.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            if colors and col_index in colors:
                item.setForeground(QColor(colors[col_index]))
            table.setItem(row_index, col_index, item)


def badge_style(color: str) -> str:
    """Return an inline QSS badge style string."""
    return (
        f"color: {color}; border: 1px solid {color}; border-radius: 8px; "
        "padding: 2px 8px; font-weight: 700;"
    )


def format_timestamp(value: datetime) -> str:
    """Format an aware UTC timestamp for tables and logs."""
    return value.strftime("%H:%M:%S")


def muted_label(text: str) -> QLabel:
    """Return a small muted caption label."""
    label = QLabel(text)
    label.setStyleSheet(f"color: {TEXT_MUTED};")
    label.setProperty("role", "subtitle")
    return label


def color_for_health(score: float) -> str:
    """Map a 0-100 health score to green / amber / crimson."""
    if score >= 85.0:
        return status_color("NORMAL")
    if score >= 65.0:
        return WARNING_RANGE_A
    return FAULT_CRITICAL
