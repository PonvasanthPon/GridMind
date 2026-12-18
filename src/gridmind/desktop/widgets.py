"""Reusable native Qt 6 widgets for the GRIDMIND Desktop workstation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QSlider,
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
from gridmind.schemas import EcrioAlertEnvelope, SimulationTimelineEntry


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
    """Compact pinned top alarm strip showing the newest active alarms."""

    MAX_ROWS = 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopTicker")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(2)
        header = QHBoxLayout()
        self.header_label = QLabel("LIVE ALARM TICKER")
        self.header_label.setProperty("role", "cardTitle")
        header.addWidget(self.header_label)
        header.addStretch(1)
        self.count_label = QLabel("0 active alarms")
        self.count_label.setProperty("role", "mono")
        self.count_label.setFont(mono_font(8))
        header.addWidget(self.count_label)
        layout.addLayout(header)
        self.rows: list[QLabel] = []
        for _ in range(self.MAX_ROWS):
            row = QLabel("No active alarms — grid nominal")
            row.setProperty("role", "mono")
            row.setFont(mono_font(8))
            row.setStyleSheet(f"color: {TEXT_SECONDARY};")
            row.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            layout.addWidget(row)
            self.rows.append(row)
        self.active_alarm_texts: list[str] = []

    def set_alerts(self, alerts: Sequence[EcrioAlertEnvelope]) -> None:
        """Display the newest up to three alarms with severity colors."""
        ordered = sorted(
            alerts,
            key=lambda item: item.timestamp_utc,
            reverse=True,
        )
        self.count_label.setText(f"{len(alerts)} active alarms")
        self.active_alarm_texts = []
        if not ordered:
            self.rows[0].setText("No active alarms — grid nominal")
            self.rows[0].setStyleSheet(f"color: {status_color('NORMAL')};")
            for row in self.rows[1:]:
                row.setText("")
            return
        for index, row in enumerate(self.rows):
            if index >= len(ordered):
                row.setText("")
                continue
            alert = ordered[index]
            stamp = alert.timestamp_utc.strftime("%H:%M:%S")
            text = (
                f"[{alert.severity.value}] {stamp} · {alert.source_module.value} · "
                f"{alert.asset_id} — {alert.summary}"
            )
            color = severity_color(alert.severity.value)
            row.setText(text)
            row.setStyleSheet(f"color: {color}; font-weight: 600;")
            self.active_alarm_texts.append(text)


class TimelineScrubber(QWidget):
    """Bottom replay scrubber with PyQtGraph event-density strip and slider."""

    step_selected: Signal = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TimelineScrubber")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(2)
        top = QHBoxLayout()
        self.title_label = QLabel("INTERACTIVE TIMELINE SCRUBBER")
        self.title_label.setProperty("role", "cardTitle")
        top.addWidget(self.title_label)
        top.addStretch(1)
        self.step_label = QLabel("Replay Step: 0/0 — run simulation to record telemetry")
        self.step_label.setProperty("role", "mono")
        self.step_label.setFont(mono_font(8))
        top.addWidget(self.step_label)
        layout.addLayout(top)

        self.density_plot = pg.PlotWidget(background=BG_CANVAS)
        self.density_plot.setFixedHeight(54)
        self.density_plot.setMenuEnabled(False)
        self.density_plot.hideButtons()
        self.density_plot.setMouseEnabled(x=False, y=False)
        plot_item = self.density_plot.getPlotItem()
        plot_item.hideAxis("left")
        plot_item.hideAxis("bottom")
        plot_item.setMouseEnabled(x=False, y=False)
        self._density_item: pg.BarGraphItem | None = None
        layout.addWidget(self.density_plot)

        self.step_slider = QSlider(Qt.Orientation.Horizontal)
        self.step_slider.setMinimum(0)
        self.step_slider.setMaximum(0)
        self.step_slider.setEnabled(False)
        self.step_slider.setTracking(True)
        self.step_slider.valueChanged.connect(self._on_slider_changed)
        layout.addWidget(self.step_slider)
        self._updating = False

    def _on_slider_changed(self, value: int) -> None:
        if self._updating:
            return
        self.step_selected.emit(int(value))

    def update_history(
        self,
        history: Sequence[SimulationTimelineEntry],
        replay_index: int | None,
    ) -> None:
        """Refresh the event-density bars and slider position."""
        entries = list(history)
        plot_item = self.density_plot.getPlotItem()
        if self._density_item is not None:
            plot_item.removeItem(self._density_item)
            self._density_item = None
        if entries:
            xs = [index for index, _ in enumerate(entries)]
            heights = [
                max(
                    0.15,
                    float(entry.alerts_count + entry.directives_count),
                )
                for entry in entries
            ]
            self._density_item = pg.BarGraphItem(
                x=xs,
                height=heights,
                width=0.8,
                brush=ACCENT,
                pen=None,
            )
            plot_item.addItem(self._density_item)
        self._updating = True
        try:
            count = len(entries)
            self.step_slider.setEnabled(count > 0)
            self.step_slider.setMaximum(max(0, count - 1))
            if count == 0:
                self.step_slider.setValue(0)
                self.step_label.setText(
                    "Replay Step: 0/0 — run simulation to record telemetry"
                )
            else:
                selected = (
                    replay_index
                    if replay_index is not None and 0 <= replay_index < count
                    else count - 1
                )
                self.step_slider.setValue(selected)
                entry = entries[selected]
                mode = "REPLAY" if replay_index is not None else "LIVE"
                self.step_label.setText(
                    f"{mode} · Replay Step {selected + 1}/{count} · "
                    f"sim_step={entry.sim_step} · health={entry.platform_health_score:.2f} · "
                    f"alerts={entry.alerts_count} · directives={entry.directives_count}"
                )
        finally:
            self._updating = False


def make_plot(
    *,
    title: str = "",
    left_label: str = "",
    bottom_label: str = "",
    legend: bool = False,
    min_height: int = 220,
) -> pg.PlotWidget:
    """Create a dark styled pyqtgraph plot with grid and axis labels."""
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
        axis.setTextPen(TEXT_SECONDARY)
    if legend:
        legend_item = plot_item.addLegend()
        legend_item.setLabelTextColor(TEXT_PRIMARY)
        legend_item.setBrush(QColor(18, 24, 33, 210))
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
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                )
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
