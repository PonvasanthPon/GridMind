"""Headless Qt 6 regression tests for v6.2.0 industrial UI polish."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QHeaderView,
    QLabel,
    QToolButton,
)

from gridmind.desktop import __version__
from gridmind.desktop.icons import make_cad_pixmap
from gridmind.desktop.main_window import GridMindMainWindow
from gridmind.desktop.theme import build_stylesheet
from gridmind.desktop.tools_dialogs import AIModelManagerDialog, ElectricalCalcDialog

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication([])


@contextmanager
def _open_window(tmp_path: Path) -> Iterator[GridMindMainWindow]:
    settings = QSettings(
        str(tmp_path / "v62_settings.ini"),
        QSettings.Format.IniFormat,
    )
    window = GridMindMainWindow(
        project_root=ROOT,
        sync_mode=True,
        db_path=tmp_path / "v62_ui.sqlite",
        settings=settings,
    )
    window.resize(1366, 768)
    window.show()
    QApplication.processEvents()
    try:
        yield window
    finally:
        window.unsaved_changes_handler = lambda: "discard"
        window.close()


def test_v620_ribbon_fits_all_study_modes_without_clipping(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        qapp.processEvents()
        assert __version__ == "6.2.0"
        assert "GRIDMIND Power System Workstation v6.2.0 — [" in window.windowTitle()
        toolbar = window.ribbon_toolbar
        assert toolbar.width() == 1366
        study_labels = [
            "Load Flow",
            "Thermal",
            "FLISR",
            "Microgrid",
            "State Est",
            "Energy Loss",
            "Scenario Lab",
            "Reports",
        ]
        assert [b.text() for b in window.study_buttons.values()] == study_labels
        for key, button in window.study_buttons.items():
            assert button.isVisible(), key
            assert button.geometry().right() <= toolbar.width(), key
            assert 50 <= button.width() <= 60, (key, button.width())
            assert button.height() == 42, (key, button.height())
            assert button.iconSize().width() == 20
            assert button.iconSize().height() == 20
        assert window.study_buttons["load_flow"].isChecked() is True
        assert window.study_buttons["reports"].isVisible() is True
        ext_button = toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
        assert ext_button is None or ext_button.isVisible() is False
        assert window.feeder_combo.width() == 88
        assert window.scenario_combo.width() == 108
        assert window.speed_combo.width() == 58
        ribbon_buttons = [
            action_widget
            for action in toolbar.actions()
            if (action_widget := toolbar.widgetForAction(action)) is not None
            and isinstance(action_widget, QToolButton)
            and action_widget is not ext_button
        ]
        for button in ribbon_buttons:
            assert button.isVisible() is True
            assert button.height() == 42
        for kind in ("run", "loadflow", "scenario", "reports"):
            pixmap = make_cad_pixmap(kind, 20)
            assert pixmap.width() == 40
            assert pixmap.height() == 40
            assert pixmap.devicePixelRatio() == pytest.approx(2.0)
        stylesheet = build_stylesheet()
        assert "background-color: #DCE8F8" in stylesheet
        assert "border-bottom: 2px solid #1565C0" in stylesheet


def test_v620_external_legend_bars_and_plot_headroom(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        qapp.processEvents()
        plots_by_mode = {
            "load_flow": (
                window.load_flow_screen.hotspot_plot,
                window.load_flow_screen.voltage_plot,
            ),
            "thermal": (window.transformer_screen.hotspot_plot,),
            "state_est": (window.state_estimation_screen.voltage_plot,),
            "microgrid": (
                window.renewable_screen.dispatch_plot,
                window.renewable_screen.soc_plot,
            ),
            "energy_loss": (window.energy_loss_screen.waterfall_plot,),
        }
        for mode, charts in plots_by_mode.items():
            assert window.switch_study_mode(mode) is True
            qapp.processEvents()
            for chart in charts:
                plot_item = chart.getPlotItem()
                assert getattr(plot_item, "legend", None) is None
                assert chart.legend_bar.isVisible() is True
                assert chart.legend_bar.entries
                assert chart.legend_bar.height() <= 24
                assert chart.title_label.isVisible() is True
                assert chart.title_label.geometry().bottom() < (
                    chart.legend_bar.geometry().top()
                )
                assert chart.legend_bar.geometry().bottom() < (
                    chart.plot_widget.geometry().top()
                )
                assert "#CBD5E1" in chart.plot_widget.styleSheet()
                assert "background-color: #FFFFFF" in chart.plot_widget.styleSheet()
                bar_labels = [
                    label
                    for label in chart.legend_bar.findChildren(QLabel)
                    if label.text()
                ]
                assert len(bar_labels) == len(chart.legend_bar.entries)
                for label in bar_labels:
                    right = label.mapTo(
                        chart.legend_bar, label.rect().topRight()
                    ).x()
                    assert right <= chart.legend_bar.width()

        load_flow = window.load_flow_screen
        hotspot_labels = [
            entry.label for entry in load_flow.hotspot_plot.legend_bar.entries
        ]
        assert hotspot_labels[:4] == [
            "xfm1",
            "sub",
            "110 °C (Warning)",
            "120 °C (Critical)",
        ]
        assert [
            entry.label for entry in load_flow.voltage_plot.legend_bar.entries
        ] == ["Phase A (Va)", "Phase B (Vb)", "Phase C (Vc)"]

        y_low, y_high = cast(
            Any, load_flow.hotspot_plot.getPlotItem().getViewBox()
        ).viewRange()[1]
        span = y_high - y_low
        assert y_high - 120.0 >= 0.10 * span
        assert 110.0 - y_low >= 0.10 * span
        v_low, v_high = cast(
            Any, load_flow.voltage_plot.getPlotItem().getViewBox()
        ).viewRange()[1]
        v_span = v_high - v_low
        assert v_high - 1.05 >= 0.10 * v_span
        assert 0.95 - v_low >= 0.10 * v_span


def test_v620_scenario_lab_card_layout_and_before_after_table(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        assert window.switch_study_mode("scenario_lab") is True
        lab = window.scenario_lab_screen
        qapp.processEvents()
        assert len(lab.injector_cards) == 8
        for key, card in lab.injector_cards.items():
            assert card.objectName() == "ScenarioCard"
            title = lab.injector_titles[key]
            assert title.text() == key.replace("_", " ").upper()
            assert "8.5pt" in title.styleSheet()
            assert card.geometry().right() <= lab.cards_scroll.viewport().width() + 10
            target = lab.injector_targets[key]
            assert target.minimumWidth() >= 120
        for key, target in lab.injector_targets.items():
            assert target.width() >= 110, (key, target.width())
        for button in lab.injector_buttons.values():
            assert button.property("inject") == "true"
            assert button.text() == "Inject Disturbance"

        lab.inject('TRANSFORMER_OVERLOAD')
        qapp.processEvents()
        assert lab.last_injection_response is not None
        assert "executed at step" in lab.response_label.text()
        assert "responding modules:" in lab.response_label.text()
        assert "requires_operator_approval=True" in lab.response_label.text()
        assert "auto_disconnect=False" in lab.response_label.text()

        table = lab.before_after_table
        assert table.columnCount() == 4
        header_items = [
            table.horizontalHeaderItem(i) for i in range(4)
        ]
        assert all(item is not None for item in header_items)
        assert [
            item.text() for item in header_items if item is not None
        ] == ["Metric", "Before", "After", "Delta"]
        header = table.horizontalHeader()
        assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Stretch
        assert table.columnWidth(1) == 95
        assert table.columnWidth(2) == 95
        assert table.columnWidth(3) == 85
        assert table.rowCount() >= 5
        for row in range(table.rowCount()):
            metric_item = table.item(row, 0)
            before_item = table.item(row, 1)
            after_item = table.item(row, 2)
            delta_item = table.item(row, 3)
            assert metric_item is not None and metric_item.text()
            assert before_item is not None and before_item.text()
            assert after_item is not None and after_item.text()
            assert delta_item is not None and delta_item.text()
            assert int(before_item.textAlignment()) & int(
                Qt.AlignmentFlag.AlignRight
            )
            assert int(after_item.textAlignment()) & int(
                Qt.AlignmentFlag.AlignRight
            )
            assert int(delta_item.textAlignment()) & int(
                Qt.AlignmentFlag.AlignRight
            )
            delta_color = delta_item.foreground().color().name().upper()
            assert delta_color in {"#2E7D32", "#C62828"}
        assert table.verticalScrollBar().maximum() == 0
        cards_bottom = lab.injector_cards["TRANSFORMER_OVERLOAD"].mapTo(
            lab, lab.injector_cards["TRANSFORMER_OVERLOAD"].rect().bottomLeft()
        ).y()
        assert cards_bottom > 0
        assert lab.before_after_table.geometry().bottom() <= lab.height()


def test_v620_bottom_tab_label_generation_and_storage(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        qapp.processEvents()
        panel = window.study_results
        label = panel.tabs.tabText(2)
        assert "_Storage" not in label
        assert label.replace("&&", "&") == "Generation & Storage"
        assert panel.tabs.count() == 6


def test_v620_ai_model_manager_output_shape_untruncated(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        dialog = window.show_ai_model_manager()
        qapp.processEvents()
        assert isinstance(dialog, AIModelManagerDialog)
        assert dialog.size().width() == 1120
        assert dialog.size().height() == 680
        table = dialog.models_table
        header = table.horizontalHeader()
        assert header.sectionResizeMode(3) == QHeaderView.ResizeMode.Stretch
        assert table.textElideMode() == Qt.TextElideMode.ElideNone
        assert table.columnCount() == 6
        metrics = QFontMetrics(table.font())
        widest = 0
        for row in range(table.rowCount()):
            item = table.item(row, 3)
            assert item is not None
            assert "float32" in item.text()
            widest = max(widest, metrics.horizontalAdvance(item.text()))
        assert table.columnWidth(3) >= widest + 10
        dialog.close()


def test_v620_overview_full_width_sidebar_tabs_and_sld_overlaps(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        qapp.processEvents()
        assert window.sld_view.overlapping_label_pairs() == []
        assert window.sld_view.label_overlap_count == 0

        tab_bar = window.left_tabs.tabBar()
        assert tab_bar.usesScrollButtons() is False
        assert window.left_tabs.count() == 3
        for index in range(window.left_tabs.count()):
            assert tab_bar.tabRect(index).right() <= tab_bar.width()
        visible_scroll_buttons = [
            child
            for child in tab_bar.findChildren(QToolButton)
            if child.isVisible()
        ]
        assert visible_scroll_buttons == []

        window.navigation_sidebar.trigger_destination("overview")
        qapp.processEvents()
        assert window.current_study_mode == "overview"
        assert window.sld_view.isHidden() is True
        assert window.top_splitter.sizes()[0] == 0
        overview = window.overview_screen
        assert len(overview.kpi_cards) == 16
        accent_colors = {
            card.accent_color for card in overview.kpi_cards.values()
        }
        assert accent_colors <= {"#1565C0", "#2E7D32", "#D97706", "#C62828"}
        assert "#1565C0" in accent_colors
        assert "#C62828" in accent_colors
        assert all(card.height() <= 60 for card in overview.kpi_cards.values())
        viewport = overview.content_scroll.viewport()
        module_top = overview.module_table.mapTo(
            viewport, overview.module_table.rect().topLeft()
        ).y()
        module_bottom = overview.module_table.mapTo(
            viewport, overview.module_table.rect().bottomLeft()
        ).y()
        assert 0 <= module_top < module_bottom <= viewport.height()
        loops_box = overview.loops_plot.parentWidget()
        assert loops_box is not None
        loops_bottom = loops_box.mapTo(
            viewport, loops_box.rect().bottomLeft()
        ).y()
        assert loops_bottom <= viewport.height()
        assert overview.module_table.verticalScrollBar().maximum() == 0

        window.navigation_sidebar.trigger_destination("digital_twin")
        qapp.processEvents()
        assert window.current_study_mode == "load_flow"
        assert window.sld_view.isHidden() is False
        assert window.top_splitter.sizes()[0] > 0
        assert window.sld_view.overlapping_label_pairs() == []

        window.action_ieee123.trigger()
        qapp.processEvents()
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        assert window.sld_view.overlapping_label_pairs() == []
        assert window.sld_view.label_overlap_count == 0

        window.action_ieee13.trigger()
        qapp.processEvents()
        assert window.last_bundle.feeder_id == "ieee13"
        assert window.sld_view.overlapping_label_pairs() == []
        assert window.sld_view.label_overlap_count == 0


def test_v620_theme_chrome_and_spinbox_controls(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    stylesheet = build_stylesheet()
    assert "gridline-color: #E2E8F0" in stylesheet
    assert "alternate-background-color: #F8FAFC" in stylesheet
    assert "background-color: #EEF2F7" in stylesheet
    assert "background-color: #CBD5E1" in stylesheet
    assert "border-top: 2px solid #1565C0" in stylesheet
    assert "QSpinBox::up-arrow" in stylesheet
    assert "QDoubleSpinBox::down-arrow" in stylesheet
    assert "spin_up.svg" in stylesheet
    assert "spin_down.svg" in stylesheet
    assets = ROOT / "src" / "gridmind" / "desktop" / "assets"
    assert (assets / "spin_up.svg").is_file()
    assert (assets / "spin_down.svg").is_file()
    dialog = ElectricalCalcDialog()
    spins = dialog.findChildren(QDoubleSpinBox)
    assert spins
    assert dialog.tabs.count() == 4
    dialog.close()
