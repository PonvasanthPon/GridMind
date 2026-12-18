"""Reusable native Qt 6 widgets for the GRIDMIND Desktop workstation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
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
    BG_PANEL,
    BORDER,
    FAULT_CRITICAL,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
    severity_color,
    status_color,
)
from gridmind.schemas import EcrioAlertEnvelope


class KpiCard(QFrame):
    """Compact industrial KPI card with monospace live value."""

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
        self.setMinimumHeight(86)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(2)
        self.title_label = QLabel(title.upper())
        self.title_label.setProperty("role", "cardTitle")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        value_row = QHBoxLayout()
        value_row.setSpacing(4)
        self.value_label = QLabel("—")
        self.value_label.setProperty("role", "monoValue")
        self.value_label.setFont(mono_font(17, bold=True))
        value_row.addWidget(self.value_label)
        self.unit_label = QLabel(unit)
        self.unit_label.setProperty("role", "subtitle")
        self.unit_label.setFont(mono_font(9))
        value_row.addWidget(self.unit_label)
        value_row.addStretch(1)
        layout.addLayout(value_row)
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setProperty("role", "subtitle")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)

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
            self.value_label.setStyleSheet(f"color: {color};")
        if subtitle is not None:
            self.subtitle_label.setText(subtitle)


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


def make_plot(
    *,
    title: str = "",
    left_label: str = "",
    bottom_label: str = "",
    legend: bool = False,
    min_height: int = 220,
    rotate_bottom_ticks: float | None = None,
) -> pg.PlotWidget:
    """Create a light CAD-styled pyqtgraph plot with grid and axis labels."""
    if rotate_bottom_ticks is not None:
        widget = pg.PlotWidget(
            background=BG_CANVAS,
            axisItems={"bottom": BusLabelAxisItem(rotate_bottom_ticks)},
        )
    else:
        widget = pg.PlotWidget(background=BG_CANVAS)
    widget.setMinimumHeight(min_height)
    widget.setMenuEnabled(False)
    widget.hideButtons()
    plot_item = widget.getPlotItem()
    plot_item.showGrid(x=True, y=True, alpha=0.16)
    if title:
        plot_item.setTitle(title, color=TEXT_PRIMARY, size="10pt")
    if left_label:
        plot_item.setLabel("left", left_label, color=TEXT_SECONDARY)
    if bottom_label:
        plot_item.setLabel("bottom", bottom_label, color=TEXT_SECONDARY)
    for axis_name in ("left", "bottom"):
        axis = plot_item.getAxis(axis_name)
        axis.setPen(BORDER)
        axis.setTextPen(TEXT_PRIMARY)
        axis.setStyle(tickFont=mono_font(7))
    if legend:
        legend_item = plot_item.addLegend(offset=(10, 6))
        legend_item.setLabelTextColor(TEXT_PRIMARY)
        legend_item.setBrush(QColor(255, 255, 255, 228))
        legend_item.setPen(BORDER)
    return widget


def configure_table(table: QTableWidget, headers: Sequence[str]) -> None:
    """Apply consistent ADMS table styling and headers."""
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
    table.setShowGrid(False)
    table.setStyleSheet(
        f"QTableWidget {{ background-color: {BG_PANEL}; "
        f"alternate-background-color: {BG_CARD}; "
        f"gridline-color: {BORDER}; }}"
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
