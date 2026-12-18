"""Sleek ADMS-style interactive timeline scrubber for GRIDMIND Desktop."""

from __future__ import annotations

from collections.abc import Sequence

import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.theme import (
    BG_CANVAS,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
from gridmind.schemas import SimulationTimelineEntry

_BASE_BLUE = "#1E88E5"
_TIMELINE_SLOTS = 96


class TimelineScrubber(QWidget):
    """Fixed 96-slot stacked event-density strip + replay slider + playhead."""

    step_selected: Signal = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TimelineScrubber")
        self.setFixedHeight(86)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 3, 8, 3)
        layout.setSpacing(1)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.title_label = QLabel("TIMELINE")
        self.title_label.setProperty("role", "cardTitle")
        top.addWidget(self.title_label)
        top.addStretch(1)
        self.step_label = QLabel(
            "LIVE · Step 0/96 · awaiting telemetry"
        )
        self.step_label.setProperty("role", "mono")
        self.step_label.setFont(mono_font(8))
        self.step_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        top.addWidget(self.step_label)
        layout.addLayout(top)

        self.density_plot = pg.PlotWidget(background=BG_CANVAS)
        self.density_plot.setFixedHeight(44)
        self.density_plot.setMenuEnabled(False)
        self.density_plot.hideButtons()
        self.density_plot.setMouseEnabled(x=False, y=False)
        plot_item = self.density_plot.getPlotItem()
        plot_item.hideAxis("left")
        plot_item.hideAxis("bottom")
        plot_item.setMouseEnabled(x=False, y=False)
        plot_item.setXRange(-0.5, float(_TIMELINE_SLOTS) - 0.5, padding=0)
        plot_item.setYRange(0.0, 1.65, padding=0)
        self._density_items: list[pg.BarGraphItem] = []
        self.playhead = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            pen=pg.mkPen("#FFFFFF", width=1.4),
        )
        plot_item.addItem(self.playhead)
        layout.addWidget(self.density_plot)

        self.step_slider = QSlider(Qt.Orientation.Horizontal)
        self.step_slider.setMinimum(0)
        self.step_slider.setMaximum(0)
        self.step_slider.setEnabled(False)
        self.step_slider.setFixedHeight(14)
        self.step_slider.setTracking(True)
        self.step_slider.valueChanged.connect(self._on_slider_changed)
        layout.addWidget(self.step_slider)
        self._updating = False
        self._entries: list[SimulationTimelineEntry] = []

    def _on_slider_changed(self, value: int) -> None:
        if self._updating:
            return
        if 0 <= value < len(self._entries):
            self._move_playhead(self._entries[value])
        self.step_selected.emit(int(value))

    def _move_playhead(self, entry: SimulationTimelineEntry) -> None:
        slot = int(entry.sim_step)
        if slot < 0 or slot >= _TIMELINE_SLOTS:
            slot = max(0, min(_TIMELINE_SLOTS - 1, slot))
        self.playhead.setValue(float(slot))

    def update_history(
        self,
        history: Sequence[SimulationTimelineEntry],
        replay_index: int | None,
        total_steps: int = _TIMELINE_SLOTS,
    ) -> None:
        """Refresh stacked event-density bars, slider and white playhead."""
        entries = list(history)
        self._entries = entries
        plot_item = self.density_plot.getPlotItem()
        for item in self._density_items:
            plot_item.removeItem(item)
        self._density_items.clear()

        slots = [
            int(entry.sim_step)
            if 0 <= int(entry.sim_step) < _TIMELINE_SLOTS
            else index
            for index, entry in enumerate(entries)
        ]
        base_xs: list[float] = []
        base_hs: list[float] = []
        amber_xs: list[float] = []
        amber_hs: list[float] = []
        amber_y0: list[float] = []
        crimson_xs: list[float] = []
        crimson_hs: list[float] = []
        crimson_y0: list[float] = []
        for slot, entry in zip(slots, entries, strict=False):
            x = float(slot)
            base_h = 0.34
            base_xs.append(x)
            base_hs.append(base_h)
            stacked = base_h
            if entry.alerts_count > 0 or entry.directives_count > 0:
                amber_h = min(
                    0.55,
                    0.18 * float(entry.directives_count)
                    + 0.14 * float(entry.alerts_count),
                )
                amber_h = max(0.16, amber_h)
                amber_xs.append(x)
                amber_hs.append(amber_h)
                amber_y0.append(stacked)
                stacked += amber_h
            if entry.flisr_fault_detected or entry.grid_anomaly_mode in (
                "PHASE_UNBALANCE_OR_OVERLOAD",
                "SENSOR_BAD_DATA_OR_BIAS",
            ):
                crimson_xs.append(x)
                crimson_hs.append(0.55)
                crimson_y0.append(stacked)

        if base_xs:
            base = pg.BarGraphItem(
                x=base_xs,
                height=base_hs,
                width=0.45,
                brush=_BASE_BLUE,
                pen=None,
            )
            plot_item.addItem(base)
            self._density_items.append(base)
        if amber_xs:
            amber = pg.BarGraphItem(
                x=amber_xs,
                height=amber_hs,
                width=0.45,
                y0=amber_y0,
                brush=WARNING_RANGE_A,
                pen=None,
            )
            plot_item.addItem(amber)
            self._density_items.append(amber)
        if crimson_xs:
            crimson = pg.BarGraphItem(
                x=crimson_xs,
                height=crimson_hs,
                width=0.45,
                y0=crimson_y0,
                brush=FAULT_CRITICAL,
                pen=None,
            )
            plot_item.addItem(crimson)
            self._density_items.append(crimson)

        total = int(total_steps) if int(total_steps) > 0 else _TIMELINE_SLOTS
        self._updating = True
        try:
            count = len(entries)
            self.step_slider.setEnabled(count > 0)
            self.step_slider.setMaximum(max(0, count - 1))
            if count == 0:
                self.step_slider.setValue(0)
                self.playhead.setValue(0.0)
                self.step_label.setText(
                    f"LIVE · Step 0/{total} · awaiting telemetry"
                )
            else:
                selected = (
                    replay_index
                    if replay_index is not None and 0 <= replay_index < count
                    else count - 1
                )
                self.step_slider.setValue(selected)
                entry = entries[selected]
                self._move_playhead(entry)
                mode = "REPLAY" if replay_index is not None else "LIVE"
                self.step_label.setText(
                    f"{mode} · Step {entry.sim_step + 1}/{total} · "
                    f"Health {entry.platform_health_score:.2f} · "
                    f"Alerts {entry.alerts_count} · "
                    f"Directives {entry.directives_count}"
                )
        finally:
            self._updating = False
