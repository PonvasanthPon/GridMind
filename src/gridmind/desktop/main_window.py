"""GRIDMIND Desktop v5.0.0 — Classic ETAP Light CAD 4-zone workstation."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

import PySide6
from PySide6.QtCore import QPointF, QProcess, QProcessEnvironment, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QCloseEvent,
    QColor,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens import (
    EnergyLossScreen,
    FaultScreen,
    LoadFlowScreen,
    RenewableScreen,
    ReportsScreen,
    ScenarioLabScreen,
    StateEstimationScreen,
    TransformerScreen,
)
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.sld_view import SingleLineDiagramView
from gridmind.desktop.study_results import StudyResultsPanel
from gridmind.desktop.symbol_palette import (
    ProjectExplorerWidget,
    SymbolPaletteWidget,
)
from gridmind.desktop.theme import (
    ACCENT,
    BLACK_SYMBOL,
    FAULT_CRITICAL,
    NAVY_BUS,
    OPEN_BREAKER_GREEN,
    TEXT_PRIMARY,
    WARNING_RANGE_A,
    build_stylesheet,
    configure_pyqtgraph,
    mono_font,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge


class GridMindMainWindow(QMainWindow):
    """Classic ETAP Light CAD 4-zone native Qt 6 engineering workstation."""

    STUDY_KEYS: tuple[str, ...] = (
        "load_flow",
        "thermal",
        "flisr",
        "microgrid",
        "state_est",
        "energy_loss",
        "scenario_lab",
        "reports",
    )
    STUDY_LABELS: ClassVar[dict[str, str]] = {
        "load_flow": "Load Flow",
        "thermal": "Thermal",
        "flisr": "FLISR",
        "microgrid": "Microgrid",
        "state_est": "State Est",
        "energy_loss": "Energy Loss",
        "scenario_lab": "Scenario Lab",
        "reports": "Reports",
    }
    STUDY_MENU_LABELS: ClassVar[dict[str, str]] = {
        "load_flow": "Load Flow / One-Line",
        "thermal": "Thermal (M1)",
        "flisr": "FLISR / Short Circuit (M2)",
        "microgrid": "Microgrid EMS (M3)",
        "state_est": "State Estimation (M4)",
        "energy_loss": "Energy Loss (M5)",
        "scenario_lab": "Scenario Lab",
        "reports": "Reports",
    }

    def __init__(
        self,
        engine: SimulationEngineBridge | None = None,
        *,
        project_root: Path | None = None,
        sync_mode: bool = True,
        db_path: str | Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = (
            project_root
            if project_root is not None
            else Path(__file__).resolve().parents[3]
        ).resolve()
        self._owns_engine = engine is None
        self.engine = (
            engine
            if engine is not None
            else SimulationEngineBridge(
                project_root=self.project_root,
                db_path=db_path,
                sync_mode=sync_mode,
                parent=self,
            )
        )
        self.last_bundle: DesktopStateBundle | None = None
        self._selected_asset_id: str | None = None
        self._updating_toolbar = False
        self._playback_speed = 1.0
        self._startup_complete = False
        self._syncing_selection = False
        self._updating_replay = False
        self._tree_signature: tuple[object, ...] = ()
        self.current_study_mode = "load_flow"
        self.last_error: str | None = None
        self.gateway_process: QProcess | None = None

        configure_pyqtgraph()
        self.setStyleSheet(build_stylesheet())
        self.setWindowTitle(
            "GRIDMIND Power System Workstation v5.0.0 — "
            "[IEEE 13-Bus Distribution Feeder - Study: Load Flow & Thermal]"
        )
        self.setMinimumSize(1280, 760)
        self.resize(1680, 980)

        self._build_menus()
        self._build_ribbon()
        self._build_left_dock()
        self._build_central_workspace()
        self._build_status_bar()
        self._build_playback_timer()
        self._connect_engine()
        self.reset_layout()

        # Pre-stepped live startup on the white CAD One-Line Diagram.
        self.engine.initialize("ieee13", "scenario_a")
        self.engine.step_simulation(1)
        self.engine.pause_playback()
        self.switch_study_mode("load_flow")

    # ----------------------------- icons ----------------------------------- #
    @staticmethod
    def _make_icon(kind: str) -> QIcon:
        pixmap = QPixmap(24, 24)
        pixmap.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(BLACK_SYMBOL), 1.8)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "run":
            painter.setBrush(QBrush(QColor(OPEN_BREAKER_GREEN)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(
                QPolygonF([QPointF(7, 4), QPointF(20, 12), QPointF(7, 20)])
            )
        elif kind == "pause":
            painter.setBrush(QBrush(QColor(WARNING_RANGE_A)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(6, 4, 4, 16)
            painter.drawRect(14, 4, 4, 16)
        elif kind == "step":
            painter.setBrush(QBrush(QColor(NAVY_BUS)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(
                QPolygonF([QPointF(4, 5), QPointF(14, 12), QPointF(4, 19)])
            )
            painter.drawRect(16, 5, 3, 14)
        elif kind == "reset":
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 2.2))
            painter.drawArc(5, 5, 14, 14, 30 * 16, 280 * 16)
            painter.setBrush(QBrush(QColor(FAULT_CRITICAL)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(
                QPolygonF([QPointF(18, 3), QPointF(21, 10), QPointF(14, 8)])
            )
        elif kind == "zoom_in":
            painter.drawEllipse(4, 4, 11, 11)
            painter.drawLine(14, 14, 20, 20)
            painter.drawLine(9, 6, 9, 13)
            painter.drawLine(6, 9, 13, 9)
        elif kind == "zoom_out":
            painter.drawEllipse(4, 4, 11, 11)
            painter.drawLine(14, 14, 20, 20)
            painter.drawLine(6, 9, 13, 9)
        elif kind == "zoom_fit":
            painter.drawRect(4, 4, 16, 16)
            painter.drawLine(4, 9, 9, 4)
            painter.drawLine(15, 4, 20, 9)
            painter.drawLine(4, 15, 9, 20)
            painter.drawLine(15, 20, 20, 15)
        elif kind == "grid":
            painter.setPen(QPen(QColor(NAVY_BUS), 2.0))
            for x in (6, 12, 18):
                for y in (6, 12, 18):
                    painter.drawPoint(x, y)
        elif kind == "contour":
            painter.setPen(QPen(QColor("#64748B"), 1.0))
            painter.setBrush(QBrush(QColor("#FACC15")))
            painter.drawRect(3, 4, 18, 16)
            painter.setBrush(QBrush(QColor("#22C55E")))
            painter.drawRect(5, 6, 6, 12)
            painter.setBrush(QBrush(QColor("#EF4444")))
            painter.drawRect(13, 6, 6, 5)
        elif kind == "labels":
            painter.setPen(QPen(QColor(TEXT_PRIMARY), 1.6))
            painter.drawLine(4, 6, 20, 6)
            painter.drawLine(4, 12, 16, 12)
            painter.drawLine(4, 18, 12, 18)
        elif kind == "loadflow":
            painter.setPen(QPen(QColor(NAVY_BUS), 2.0))
            painter.drawLine(4, 18, 20, 18)
            painter.drawLine(4, 18, 4, 4)
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 2.0))
            painter.drawLine(5, 15, 10, 9)
            painter.drawLine(10, 9, 15, 12)
            painter.drawLine(15, 12, 20, 5)
        elif kind == "thermal":
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 2.0))
            painter.drawLine(12, 4, 12, 15)
            painter.setBrush(QBrush(QColor(FAULT_CRITICAL)))
            painter.drawEllipse(9, 13, 6, 7)
        elif kind == "flisr":
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 1.8))
            painter.setBrush(QBrush(QColor("#FEF08A")))
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(13, 2),
                        QPointF(5, 13),
                        QPointF(11, 13),
                        QPointF(8, 22),
                        QPointF(19, 10),
                        QPointF(13, 10),
                    ]
                )
            )
        elif kind == "microgrid":
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.8))
            painter.drawEllipse(12, 12, 4, 4)
            for dx, dy in ((0, -8), (0, 8), (-8, 0), (8, 0)):
                painter.drawLine(12 + dx // 2, 12 + dy // 2, 12 + dx, 12 + dy)
        elif kind == "state_est":
            painter.setPen(QPen(QColor(NAVY_BUS), 1.8))
            painter.drawLine(3, 12, 8, 12)
            painter.drawLine(8, 12, 11, 5)
            painter.drawLine(11, 5, 14, 19)
            painter.drawLine(14, 19, 17, 12)
            painter.drawLine(17, 12, 21, 12)
        elif kind == "energy_loss":
            painter.setPen(Qt.PenStyle.NoPen)
            for x, h, color in (
                (4, 7, NAVY_BUS),
                (9, 13, WARNING_RANGE_A),
                (14, 10, OPEN_BREAKER_GREEN),
                (19, 16, FAULT_CRITICAL),
            ):
                painter.setBrush(QBrush(QColor(color)))
                painter.drawRect(x - 1, 21 - h, 4, h)
        elif kind == "scenario":
            painter.setPen(QPen(QColor("#7C3AED"), 1.8))
            painter.drawLine(9, 4, 9, 10)
            painter.drawLine(15, 4, 15, 10)
            painter.drawLine(9, 10, 5, 19)
            painter.drawLine(15, 10, 19, 19)
            painter.drawLine(5, 19, 19, 19)
        elif kind == "reports":
            painter.setPen(QPen(QColor(NAVY_BUS), 1.8))
            painter.drawRect(5, 3, 14, 18)
            painter.drawLine(8, 8, 16, 8)
            painter.drawLine(8, 12, 16, 12)
            painter.drawLine(8, 16, 13, 16)
        elif kind == "grid_symbol":
            painter.setPen(QPen(QColor(NAVY_BUS), 2.0))
            painter.drawLine(4, 12, 20, 12)
            painter.drawLine(8, 8, 8, 16)
            painter.drawLine(16, 8, 16, 16)
        else:
            painter.drawRect(5, 5, 14, 14)
        painter.end()
        return QIcon(pixmap)

    # ------------------------------ menus ---------------------------------- #
    def _build_menus(self) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("&File")
        self.action_ieee13 = QAction("IEEE 13 Feeder", self)
        self.action_ieee13.triggered.connect(
            lambda _checked=False: self.switch_feeder("ieee13")
        )
        file_menu.addAction(self.action_ieee13)
        self.action_ieee123 = QAction("IEEE 123 Feeder", self)
        self.action_ieee123.triggered.connect(
            lambda _checked=False: self.switch_feeder("ieee123")
        )
        file_menu.addAction(self.action_ieee123)
        file_menu.addSeparator()
        self.action_export_report = QAction("Export Report…", self)
        self.action_export_report.triggered.connect(
            lambda _checked=False: self.switch_study_mode("reports")
        )
        file_menu.addAction(self.action_export_report)
        file_menu.addSeparator()
        self.action_quit = QAction("Quit", self)
        self.action_quit.triggered.connect(lambda _checked=False: self.close())
        file_menu.addAction(self.action_quit)

        edit_menu = menu_bar.addMenu("&Edit")
        self.action_reset_layout = QAction("Reset Layout", self)
        self.action_reset_layout.triggered.connect(
            lambda _checked=False: self.reset_layout()
        )
        edit_menu.addAction(self.action_reset_layout)
        self.action_clear_injections = QAction("Clear Injections", self)
        self.action_clear_injections.triggered.connect(
            lambda _checked=False: self.clear_injections()
        )
        edit_menu.addAction(self.action_clear_injections)

        self.study_menu = menu_bar.addMenu("&Study")
        self.study_action_group = QActionGroup(self)
        self.study_action_group.setExclusive(True)
        self.study_menu_actions: dict[str, QAction] = {}
        for key in self.STUDY_KEYS:
            action = QAction(self.STUDY_MENU_LABELS[key], self)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, mode_key=key: self.switch_study_mode(mode_key)
            )
            self.study_action_group.addAction(action)
            self.study_menu.addAction(action)
            self.study_menu_actions[key] = action

        sim_menu = menu_bar.addMenu("&Simulation")
        self.action_run = QAction("Run", self)
        self.action_run.triggered.connect(
            lambda _checked=False: self.start_playback()
        )
        sim_menu.addAction(self.action_run)
        self.action_pause = QAction("Pause", self)
        self.action_pause.triggered.connect(
            lambda _checked=False: self.pause_playback()
        )
        sim_menu.addAction(self.action_pause)
        self.action_step1 = QAction("Step +1", self)
        self.action_step1.triggered.connect(
            lambda _checked=False: self.engine.step_simulation(1)
        )
        sim_menu.addAction(self.action_step1)
        self.action_step4 = QAction("Step +4", self)
        self.action_step4.triggered.connect(
            lambda _checked=False: self.engine.step_simulation(4)
        )
        sim_menu.addAction(self.action_step4)
        self.action_reset = QAction("Reset", self)
        self.action_reset.triggered.connect(
            lambda _checked=False: self.reset_simulation()
        )
        sim_menu.addAction(self.action_reset)

        view_menu = menu_bar.addMenu("&View")
        self.action_toggle_palette = QAction("Toggle Symbol Palette", self)
        self.action_toggle_palette.setCheckable(True)
        self.action_toggle_palette.setChecked(True)
        self.action_toggle_palette.toggled.connect(
            lambda checked: self.left_dock.setVisible(checked)
        )
        view_menu.addAction(self.action_toggle_palette)
        self.action_toggle_analysis = QAction("Toggle Analysis Plots", self)
        self.action_toggle_analysis.setCheckable(True)
        self.action_toggle_analysis.setChecked(True)
        self.action_toggle_analysis.toggled.connect(
            lambda checked: self.analysis_pane.setVisible(checked)
        )
        view_menu.addAction(self.action_toggle_analysis)
        self.action_toggle_results = QAction("Toggle Study Results", self)
        self.action_toggle_results.setCheckable(True)
        self.action_toggle_results.setChecked(True)
        self.action_toggle_results.toggled.connect(
            lambda checked: self.study_results.setVisible(checked)
        )
        view_menu.addAction(self.action_toggle_results)
        view_menu.addSeparator()
        self.action_voltage_contour = QAction("Voltage Contour Overlay", self)
        self.action_voltage_contour.setCheckable(True)
        self.action_voltage_contour.toggled.connect(self._set_contour)
        view_menu.addAction(self.action_voltage_contour)
        self.action_telemetry_labels = QAction("Telemetry Labels", self)
        self.action_telemetry_labels.setCheckable(True)
        self.action_telemetry_labels.setChecked(True)
        self.action_telemetry_labels.toggled.connect(self._set_labels)
        view_menu.addAction(self.action_telemetry_labels)

        tools_menu = menu_bar.addMenu("&Tools")
        self.gateway_action = QAction(
            "Start/Stop Optional Local Ecrio API Gateway", self
        )
        self.gateway_action.setCheckable(True)
        self.gateway_action.toggled.connect(self._toggle_gateway)
        tools_menu.addAction(self.gateway_action)

        help_menu = menu_bar.addMenu("&Help")
        self.action_about = QAction("About GRIDMIND", self)
        self.action_about.triggered.connect(
            lambda _checked=False: self.show_about_dialog()
        )
        help_menu.addAction(self.action_about)

    # ------------------------------ ribbon --------------------------------- #
    def _ribbon_button(
        self,
        toolbar: QToolBar,
        text: str,
        icon_kind: str,
        callback: Callable[[], object],
        *,
        checkable: bool = False,
        checked: bool = False,
    ) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setIcon(self._make_icon(icon_kind))
        button.setIconSize(QSize(22, 22))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setCheckable(checkable)
        if checkable:
            button.setChecked(checked)
        button.clicked.connect(lambda _checked=False: callback())
        toolbar.addWidget(button)
        return button

    def _build_ribbon(self) -> None:
        toolbar = QToolBar("Engineering Ribbon", self)
        toolbar.setObjectName("RibbonToolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(22, 22))
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)
        self.ribbon_toolbar = toolbar

        toolbar.addWidget(QLabel("Feeder:"))
        self.feeder_combo = QComboBox()
        self.feeder_combo.addItem("IEEE 13", "ieee13")
        self.feeder_combo.addItem("IEEE 123", "ieee123")
        toolbar.addWidget(self.feeder_combo)
        toolbar.addWidget(QLabel("Scenario:"))
        self.scenario_combo = QComboBox()
        self.scenario_combo.addItem("Scenario A", "scenario_a")
        self.scenario_combo.addItem("Scenario B", "scenario_b")
        self.scenario_combo.addItem("Scenario C", "scenario_c")
        toolbar.addWidget(self.scenario_combo)
        self.start_button = self._ribbon_button(
            toolbar, "Run", "run", self.start_playback
        )
        self.pause_button = self._ribbon_button(
            toolbar, "Pause", "pause", self.pause_playback
        )
        self.step1_button = self._ribbon_button(
            toolbar, "Step +1", "step", lambda: self.engine.step_simulation(1)
        )
        self.reset_button = self._ribbon_button(
            toolbar, "Reset", "reset", self.reset_simulation
        )
        toolbar.addWidget(QLabel("Speed:"))
        self.speed_combo = QComboBox()
        for label, value in (("1x", 1.0), ("2x", 2.0), ("5x", 5.0), ("10x", 10.0)):
            self.speed_combo.addItem(label, value)
        toolbar.addWidget(self.speed_combo)
        toolbar.addSeparator()

        self.zoom_in_button = self._ribbon_button(
            toolbar, "Zoom In", "zoom_in", lambda: self.sld_view.zoom_in()
        )
        self.zoom_out_button = self._ribbon_button(
            toolbar, "Zoom Out", "zoom_out", lambda: self.sld_view.zoom_out()
        )
        self.zoom_fit_button = self._ribbon_button(
            toolbar, "Zoom Fit", "zoom_fit", lambda: self.sld_view.fit_to_view()
        )
        self.grid_dots_button = self._ribbon_button(
            toolbar,
            "Grid Dots",
            "grid",
            lambda: self._set_grid_dots(self.grid_dots_button.isChecked()),
            checkable=True,
            checked=True,
        )
        self.contour_button = self._ribbon_button(
            toolbar,
            "Contour",
            "contour",
            lambda: self._set_contour(self.contour_button.isChecked()),
            checkable=True,
            checked=False,
        )
        self.labels_button = self._ribbon_button(
            toolbar,
            "Labels",
            "labels",
            lambda: self._set_labels(self.labels_button.isChecked()),
            checkable=True,
            checked=True,
        )
        toolbar.addSeparator()

        self.study_buttons: dict[str, QToolButton] = {}
        icon_map = {
            "load_flow": "loadflow",
            "thermal": "thermal",
            "flisr": "flisr",
            "microgrid": "microgrid",
            "state_est": "state_est",
            "energy_loss": "energy_loss",
            "scenario_lab": "scenario",
            "reports": "reports",
        }
        for key in self.STUDY_KEYS:
            button = self._ribbon_button(
                toolbar,
                self.STUDY_LABELS[key],
                icon_map[key],
                self._study_callback(key),
                checkable=True,
                checked=key == "load_flow",
            )
            self.study_buttons[key] = button
        self.study_buttons["load_flow"].setChecked(True)

        self.feeder_combo.currentIndexChanged.connect(
            self._on_feeder_combo_changed
        )
        self.scenario_combo.currentIndexChanged.connect(
            self._on_scenario_combo_changed
        )
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)

    def _study_callback(self, key: str) -> Callable[[], None]:
        def _callback() -> None:
            self.switch_study_mode(key)

        return _callback

    # ---------------------------- left dock -------------------------------- #
    def _build_left_dock(self) -> None:
        self.left_dock = QDockWidget("Symbol Palette", self)
        self.left_dock.setObjectName("SymbolPaletteDock")
        self.left_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.left_tabs = QTabWidget()
        self.symbol_palette = SymbolPaletteWidget()
        self.project_explorer = ProjectExplorerWidget()
        self.left_tabs.addTab(self.symbol_palette, "Symbol Palette")
        self.left_tabs.addTab(self.project_explorer, "Project Explorer")
        self.left_dock.setWidget(self.left_tabs)
        self.left_dock.setMinimumWidth(205)
        self.left_dock.setMaximumWidth(235)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.left_dock)
        self.symbol_palette.symbol_selected.connect(self._on_symbol_selected)
        self.project_explorer.asset_selected.connect(
            self._on_tree_asset_selected
        )

    # ------------------------ central 4-zone workspace --------------------- #
    def _build_central_workspace(self) -> None:
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)

        self.main_vertical_splitter = QSplitter(Qt.Orientation.Vertical)
        central_layout.addWidget(self.main_vertical_splitter)

        self.top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.sld_view = SingleLineDiagramView()
        self.sld_view.asset_selected.connect(self._on_asset_selected)
        self.sld_view.setMinimumWidth(480)
        self.top_splitter.addWidget(self.sld_view)

        self.analysis_pane = QFrame()
        self.analysis_pane.setObjectName("AnalysisPane")
        self.analysis_pane.setMinimumWidth(340)
        analysis_layout = QVBoxLayout(self.analysis_pane)
        analysis_layout.setContentsMargins(0, 0, 0, 0)
        analysis_layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("MdiPaneHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(8, 4, 8, 4)
        header_title = QLabel("Analysis & Plots — Real-Time Study")
        header_title.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-weight: 700; background: transparent;"
        )
        header_layout.addWidget(header_title)
        header_layout.addStretch(1)
        self.mdi_mode_label = QLabel("Load Flow")
        self.mdi_mode_label.setStyleSheet(
            f"color: {ACCENT}; font-weight: 700; background: transparent;"
        )
        header_layout.addWidget(self.mdi_mode_label)
        analysis_layout.addWidget(header)

        self.study_stack = QStackedWidget()
        self.load_flow_screen = LoadFlowScreen(self.engine)
        self.transformer_screen = TransformerScreen(self.engine)
        self.fault_screen = FaultScreen(self.engine)
        self.renewable_screen = RenewableScreen(self.engine)
        self.state_estimation_screen = StateEstimationScreen(self.engine)
        self.energy_loss_screen = EnergyLossScreen(self.engine)
        self.scenario_lab_screen = ScenarioLabScreen(self.engine)
        self.reports_screen = ReportsScreen(self.engine)
        self.study_panes: dict[str, BaseScreen] = {
            "load_flow": self.load_flow_screen,
            "thermal": self.transformer_screen,
            "flisr": self.fault_screen,
            "microgrid": self.renewable_screen,
            "state_est": self.state_estimation_screen,
            "energy_loss": self.energy_loss_screen,
            "scenario_lab": self.scenario_lab_screen,
            "reports": self.reports_screen,
        }
        for key in self.STUDY_KEYS:
            self.study_stack.addWidget(self.study_panes[key])
        analysis_layout.addWidget(self.study_stack, 1)
        self.top_splitter.addWidget(self.analysis_pane)
        self.top_splitter.setStretchFactor(0, 65)
        self.top_splitter.setStretchFactor(1, 35)
        self.top_splitter.setSizes([980, 540])
        self.main_vertical_splitter.addWidget(self.top_splitter)

        self.study_results = StudyResultsPanel()
        self.study_results.setMinimumHeight(170)
        self.main_vertical_splitter.addWidget(self.study_results)
        self.main_vertical_splitter.setStretchFactor(0, 1)
        self.main_vertical_splitter.setStretchFactor(1, 0)
        self.main_vertical_splitter.setSizes([690, 210])
        self.setCentralWidget(central)

    # ----------------------------- status bar ------------------------------ #
    def _build_status_bar(self) -> None:
        status = self.statusBar()
        status.setFixedHeight(24)
        status.setSizeGripEnabled(False)
        self.status_text_label = QLabel(
            "Case: IEEE 13-Bus Feeder | Solver: OpenDSS | Step: 0/96 | "
            "Health: — | ONNX: 8/8 | FLISR: Approval Required | "
            "NTL: Audit-Only | REAL-TIME SIMULATED TELEMETRY"
        )
        self.status_text_label.setFont(mono_font(8))
        status.addWidget(self.status_text_label, 1)
        replay_label = QLabel("Replay:")
        replay_label.setFont(mono_font(8))
        status.addPermanentWidget(replay_label)
        self.replay_slider = QSlider(Qt.Orientation.Horizontal)
        self.replay_slider.setRange(0, 0)
        self.replay_slider.setFixedWidth(130)
        self.replay_slider.setEnabled(False)
        self.replay_slider.setToolTip("Scrub recorded simulated timeline steps")
        self.replay_slider.valueChanged.connect(self._on_replay_slider_changed)
        status.addPermanentWidget(self.replay_slider)

    def _build_playback_timer(self) -> None:
        self.playback_timer = QTimer(self)
        self.playback_timer.setInterval(1500)
        self.playback_timer.timeout.connect(self._on_playback_tick)

    def _connect_engine(self) -> None:
        self.engine.snapshot_ready.connect(self._on_snapshot)
        self.engine.action_completed.connect(self._on_action_completed)
        self.engine.error_occurred.connect(self._on_error)

    # ----------------------------- actions --------------------------------- #
    def switch_feeder(self, feeder_id: str) -> None:
        index = self.feeder_combo.findData(feeder_id)
        if index >= 0:
            self.feeder_combo.setCurrentIndex(index)

    def switch_scenario(self, scenario_id: str) -> None:
        index = self.scenario_combo.findData(scenario_id)
        if index >= 0:
            self.scenario_combo.setCurrentIndex(index)

    def _current_feeder_id(self) -> str:
        data = self.feeder_combo.currentData()
        return str(data) if isinstance(data, str) else "ieee13"

    def _current_scenario_id(self) -> str:
        data = self.scenario_combo.currentData()
        return str(data) if isinstance(data, str) else "scenario_a"

    def _on_feeder_combo_changed(self, _index: int) -> None:
        if self._updating_toolbar:
            return
        self.reset_simulation()

    def _on_scenario_combo_changed(self, _index: int) -> None:
        if self._updating_toolbar:
            return
        self.reset_simulation()

    def _on_speed_changed(self, _index: int) -> None:
        if self._updating_toolbar:
            return
        data = self.speed_combo.currentData()
        if isinstance(data, (int, float)) and not isinstance(data, bool):
            self._playback_speed = float(data)
            self._update_timer_interval()
            self.engine.set_speed(self._playback_speed)

    def _update_timer_interval(self) -> None:
        self.playback_timer.setInterval(
            max(200, int(1500.0 / max(0.1, self._playback_speed)))
        )

    def start_playback(self) -> None:
        self.engine.start_playback()
        if not self.playback_timer.isActive():
            self._update_timer_interval()
            self.playback_timer.start()

    def pause_playback(self) -> None:
        self.playback_timer.stop()
        self.engine.pause_playback()

    def reset_simulation(self) -> None:
        self.playback_timer.stop()
        self.engine.reset_simulation(
            self._current_feeder_id(), self._current_scenario_id()
        )

    def clear_injections(self) -> None:
        self.reset_simulation()

    def _on_playback_tick(self) -> None:
        if (
            self.last_bundle is not None
            and self.last_bundle.simulation.status == "RUNNING"
        ):
            self.engine.step_simulation(1)

    def _on_replay_slider_changed(self, value: int) -> None:
        if self._updating_replay:
            return
        if self.last_bundle is not None and self.last_bundle.history:
            self.engine.seek_history_step(int(value))

    def switch_study_mode(self, mode: str) -> bool:
        key = mode
        if key not in self.study_panes:
            for candidate, label in self.STUDY_LABELS.items():
                if mode in (label, self.STUDY_MENU_LABELS[candidate]):
                    key = candidate
                    break
        if key not in self.study_panes:
            return False
        self.current_study_mode = key
        self.study_stack.setCurrentWidget(self.study_panes[key])
        self.mdi_mode_label.setText(self.STUDY_LABELS[key])
        for candidate, button in self.study_buttons.items():
            button.blockSignals(True)
            button.setChecked(candidate == key)
            button.blockSignals(False)
        for candidate, action in self.study_menu_actions.items():
            action.blockSignals(True)
            action.setChecked(candidate == key)
            action.blockSignals(False)
        self._update_sheet_title()
        return True

    def _update_sheet_title(self) -> None:
        if self.last_bundle is None:
            feeder = "IEEE 13-Bus"
        else:
            feeder = (
                "IEEE 123-Bus"
                if self.last_bundle.feeder_id == "ieee123"
                else "IEEE 13-Bus"
            )
        label = self.STUDY_LABELS.get(self.current_study_mode, "Load Flow")
        if self.current_study_mode == "load_flow":
            suffix = "Load Flow & Thermal Analysis"
        else:
            suffix = f"{label} Study"
        self.sld_view.set_sheet_title(
            f"{feeder} Distribution Feeder — {suffix}"
        )

    def _set_grid_dots(self, checked: bool) -> None:
        if hasattr(self, "sld_view"):
            self.sld_view.set_overlay_option("show_grid_dots", checked)
        if self.grid_dots_button.isChecked() != checked:
            self.grid_dots_button.blockSignals(True)
            self.grid_dots_button.setChecked(checked)
            self.grid_dots_button.blockSignals(False)

    def _set_contour(self, checked: bool) -> None:
        if hasattr(self, "sld_view"):
            self.sld_view.set_overlay_option("voltage_contour", checked)
        if self.contour_button.isChecked() != checked:
            self.contour_button.blockSignals(True)
            self.contour_button.setChecked(checked)
            self.contour_button.blockSignals(False)
        if self.action_voltage_contour.isChecked() != checked:
            self.action_voltage_contour.blockSignals(True)
            self.action_voltage_contour.setChecked(checked)
            self.action_voltage_contour.blockSignals(False)

    def _set_labels(self, checked: bool) -> None:
        if hasattr(self, "sld_view"):
            self.sld_view.set_overlay_option("show_labels", checked)
        if self.labels_button.isChecked() != checked:
            self.labels_button.blockSignals(True)
            self.labels_button.setChecked(checked)
            self.labels_button.blockSignals(False)
        if self.action_telemetry_labels.isChecked() != checked:
            self.action_telemetry_labels.blockSignals(True)
            self.action_telemetry_labels.setChecked(checked)
            self.action_telemetry_labels.blockSignals(False)

    def reset_layout(self) -> None:
        self.left_dock.setVisible(True)
        self.analysis_pane.setVisible(True)
        self.study_results.setVisible(True)
        self.action_toggle_palette.setChecked(True)
        self.action_toggle_analysis.setChecked(True)
        self.action_toggle_results.setChecked(True)
        self.left_dock.setMinimumWidth(205)
        self.left_dock.setMaximumWidth(235)
        self.resizeDocks([self.left_dock], [220], Qt.Orientation.Horizontal)
        self.top_splitter.setSizes([980, 540])
        self.main_vertical_splitter.setSizes([690, 210])

    # ----------------------------- snapshots ------------------------------- #
    @staticmethod
    def _primary_asset_id(bundle: DesktopStateBundle) -> str | None:
        nodes = list(bundle.topology.nodes)
        for node in nodes:
            if node.node_id == "transformer:xfm1":
                return node.node_id
        transformers = [
            node for node in nodes if node.asset_type == "TRANSFORMER"
        ]
        if transformers:
            best = max(
                transformers,
                key=lambda node: (float(node.loading_pct), node.node_id),
            )
            return best.node_id
        substations = [
            node for node in nodes if node.asset_type == "SUBSTATION"
        ]
        if substations:
            return sorted(substations, key=lambda node: node.node_id)[0].node_id
        if nodes:
            return sorted(nodes, key=lambda node: node.node_id)[0].node_id
        return None

    def _on_snapshot(self, bundle: object) -> None:
        if not isinstance(bundle, DesktopStateBundle):
            return
        if not self._startup_complete:
            if bundle.simulation.current_step < 1:
                return
            self._startup_complete = True
        self.last_bundle = bundle
        simulation = bundle.simulation
        self._updating_toolbar = True
        try:
            feeder_index = self.feeder_combo.findData(bundle.feeder_id)
            if feeder_index >= 0:
                self.feeder_combo.setCurrentIndex(feeder_index)
            scenario_index = self.scenario_combo.findData(bundle.scenario_id)
            if scenario_index >= 0:
                self.scenario_combo.setCurrentIndex(scenario_index)
            speed_index = self.speed_combo.findData(simulation.speed_multiplier)
            if speed_index >= 0:
                self.speed_combo.setCurrentIndex(speed_index)
        finally:
            self._updating_toolbar = False
        self._playback_speed = float(simulation.speed_multiplier)
        self._update_sheet_title()
        self._update_status_bar(bundle)
        self._update_replay_slider(bundle)

        topology = bundle.topology
        self.symbol_palette.update_counts(topology)
        signature = (
            topology.feeder_id,
            tuple(node.node_id for node in topology.nodes),
            tuple(edge.edge_id for edge in topology.edges),
        )
        if signature != self._tree_signature:
            self._tree_signature = signature
            self.project_explorer.populate(topology)

        substation_kw: float | None = None
        if bundle.replay_entry is not None:
            substation_kw = float(bundle.replay_entry.substation_import_kw)
        elif bundle.history:
            substation_kw = float(bundle.history[-1].substation_import_kw)
        substation_q: float | None = None
        if bundle.latest_output is not None:
            substation_q = float(bundle.latest_output.frame.substation_q_kvar)
        ntl_buses = {
            str(case.bus_id).lower()
            for case in bundle.ntl_cases.cases
            if case.bus_id and not case.status.value.startswith("CLEARED")
        }
        self.sld_view.set_topology(
            topology,
            substation_import_kw=substation_kw,
            substation_q_kvar=substation_q,
            ntl_buses=ntl_buses,
        )
        for pane in self.study_panes.values():
            pane.update_bundle(bundle)
        self.study_results.update_bundle(bundle)

        desired_asset = self._selected_asset_id
        if desired_asset is not None and self.sld_view.asset_payload(
            desired_asset
        ) is None:
            desired_asset = None
        if desired_asset is None:
            desired_asset = self._primary_asset_id(bundle)
        if desired_asset is not None:
            self._syncing_selection = True
            try:
                self.sld_view.select_asset(desired_asset)
            finally:
                self._syncing_selection = False
            payload = self.sld_view.asset_payload(desired_asset)
            if payload is not None:
                self._selected_asset_id = desired_asset
                self.study_results.set_asset_payload(payload)
                self.project_explorer.select_asset(desired_asset)

        if simulation.status == "COMPLETED":
            self.playback_timer.stop()
        self.setWindowTitle(
            f"GRIDMIND Power System Workstation v5.0.0 — "
            f"[{self._feeder_title(bundle.feeder_id)} - Study: "
            f"{self.STUDY_LABELS.get(self.current_study_mode, 'Load Flow')}]"
        )

    @staticmethod
    def _feeder_title(feeder_id: str) -> str:
        return (
            "IEEE 123-Bus Distribution Feeder"
            if feeder_id == "ieee123"
            else "IEEE 13-Bus Distribution Feeder"
        )

    def _update_status_bar(self, bundle: DesktopStateBundle) -> None:
        simulation = bundle.simulation
        feeder_title = (
            "IEEE 123-Bus Feeder"
            if bundle.feeder_id == "ieee123"
            else "IEEE 13-Bus Feeder"
        )
        self.status_text_label.setText(
            f"Case: {feeder_title}  |  Solver: OpenDSS  |  "
            f"Step: {simulation.current_step}/{simulation.total_steps} "
            f"({simulation.status})  |  "
            f"Health: {bundle.unified.platform_health_score:.2f}  |  "
            f"ONNX: {bundle.plugin_count}/8  |  FLISR: Approval Required  |  "
            "NTL: Audit-Only  |  REAL-TIME SIMULATED TELEMETRY"
        )

    def _update_replay_slider(self, bundle: DesktopStateBundle) -> None:
        self._updating_replay = True
        try:
            history = list(bundle.history)
            self.replay_slider.setEnabled(len(history) > 0)
            self.replay_slider.setRange(0, max(0, len(history) - 1))
            if history:
                selected = (
                    bundle.replay_index
                    if bundle.replay_index is not None
                    and 0 <= bundle.replay_index < len(history)
                    else len(history) - 1
                )
                self.replay_slider.setValue(selected)
            else:
                self.replay_slider.setValue(0)
        finally:
            self._updating_replay = False

    def _on_action_completed(self, title: str, message: str) -> None:
        self.statusBar().showMessage(f"{title}: {message}", 10000)

    def _on_error(self, message: str) -> None:
        self.last_error = message
        self.statusBar().showMessage(f"ENGINE ERROR: {message}", 12000)

    # ----------------------------- selection ------------------------------- #
    def _on_symbol_selected(self, key: str) -> None:
        matches = self.sld_view.set_asset_filter(key)
        if matches > 0:
            first = self.sld_view.matching_asset_ids(key)[0]
            self.sld_view.select_asset(first)
        self.statusBar().showMessage(
            f"Symbol filter: {key} — {matches} matching assets", 5000
        )

    def _on_tree_asset_selected(self, asset_id: str) -> None:
        if not self.sld_view.select_asset(asset_id):
            return
        item = self.sld_view.node_items.get(asset_id)
        if item is not None:
            self.sld_view.centerOn(item.pos())
        edge = self.sld_view.edge_items.get(asset_id)
        if edge is not None:
            self.sld_view.centerOn(edge.midpoint())

    def _on_asset_selected(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        asset_id = payload.get("asset_id")
        if not isinstance(asset_id, str):
            return
        self._selected_asset_id = asset_id
        self.study_results.set_asset_payload(payload)
        self.project_explorer.select_asset(asset_id)
        if not self._syncing_selection:
            self.study_results.show_inspector()

    def inspect_asset(self, asset_id: str) -> bool:
        return self.sld_view.select_asset(asset_id)

    # ----------------------------- tools / help ---------------------------- #
    def _toggle_gateway(self, checked: bool) -> None:
        if checked:
            if self.gateway_process is None:
                process = QProcess(self)
                process.setWorkingDirectory(str(self.project_root))
                env = QProcessEnvironment.systemEnvironment()
                existing = env.value("PYTHONPATH", "")
                src_path = str(self.project_root / "src")
                env.insert(
                    "PYTHONPATH",
                    f"{src_path}{os.pathsep}{existing}" if existing else src_path,
                )
                process.setProcessEnvironment(env)
                self.gateway_process = process
            self.gateway_process.start(
                sys.executable,
                [
                    "-m",
                    "uvicorn",
                    "gridmind.edge_runtime.api:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8000",
                ],
            )
            self.statusBar().showMessage(
                "Optional Ecrio Open-API gateway starting on http://127.0.0.1:8000/docs",
                8000,
            )
        else:
            if self.gateway_process is not None:
                self.gateway_process.terminate()
                if not self.gateway_process.waitForFinished(2000):
                    self.gateway_process.kill()
            self.statusBar().showMessage(
                "Optional Ecrio Open-API gateway stopped", 6000
            )

    def about_text(self) -> str:
        return (
            f"GRIDMIND Power System Workstation v5.0.0 — Classic ETAP Light CAD "
            f"Engineering Workstation (Qt {PySide6.__version__}, PySide6 + PyQtGraph)\n\n"
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN\n"
            "Decision support only. Zero physical hardware control; no browser, "
            "no web view, no Electron.\n\n"
            "Safety boundaries:\n"
            "• FLISR: requires_operator_approval=True — OPERATOR APPROVAL REQUIRED "
            "— DO NOT AUTO-EXECUTE.\n"
            "• NTL: auto_disconnect=False — Audit-Only: Auto-Disconnect Disabled.\n"
            "• Integration: GENERIC_OPEN_API_EMULATION; proprietary_sdk_used=False; "
            "no proprietary Ecrio SDK binaries are executed.\n"
            "• Module 1: IEEE C57.91-2011 thermal monitoring; no multi-year RUL claims.\n"
            "• Physics & AI: OpenDSS three-phase unbalanced power flow, 8 SHA-256 "
            "verified ONNX Runtime plugins, HiGHS MILP and WLS state estimation."
        )

    def show_about_dialog(self) -> None:
        QMessageBox.about(
            self,
            "About GRIDMIND — Software-Only & Safety Boundaries",
            self.about_text(),
        )

    # ----------------------------- lifecycle ------------------------------- #
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self.playback_timer.stop()
        if self.gateway_process is not None:
            self.gateway_process.terminate()
            if not self.gateway_process.waitForFinished(1500):
                self.gateway_process.kill()
        if self._owns_engine:
            self.engine.shutdown()
        super().closeEvent(event)
