"""GRIDMIND Desktop main workstation window (9 screens, docks, scrubber)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import PySide6
from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens import (
    DigitalTwinScreen,
    EnergyLossScreen,
    FaultScreen,
    OverviewScreen,
    RenewableScreen,
    ReportsScreen,
    ScenarioLabScreen,
    StateEstimationScreen,
    TransformerScreen,
)
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    ENERGIZED_NORMAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    build_stylesheet,
    configure_pyqtgraph,
    mono_font,
    severity_color,
    status_color,
)
from gridmind.desktop.timeline import TimelineScrubber
from gridmind.desktop.widgets import (
    AlarmTickerBar,
    PillLabel,
    configure_table,
    format_timestamp,
    set_table_rows,
)
from gridmind.desktop.worker import (
    DesktopStateBundle,
    SimulationEngineBridge,
)
from gridmind.schemas import (
    CrossModuleDirective,
    DigitalTwinEdge,
    DigitalTwinNode,
)


class GridMindMainWindow(QMainWindow):
    """Native Qt 6 ADMS / ETAP engineering workstation shell."""

    SCREEN_ORDER = (
        "Overview",
        "Digital Twin",
        "Transformer Analytics",
        "Fault Management",
        "Renewable Management",
        "Grid State Estimation",
        "Energy Intelligence",
        "Scenario Laboratory",
        "Reports",
    )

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
        self.gateway_process: QProcess | None = None

        configure_pyqtgraph()
        self.setStyleSheet(build_stylesheet())
        self.setWindowTitle(
            "GRIDMIND Desktop v4.0.0 — Edge AI Digital Twin Engineering Workstation"
        )
        self.setMinimumSize(1280, 820)
        self.resize(1560, 980)

        self._build_menus()
        self._build_toolbar()
        self._build_central_area()
        self._build_docks()
        self._build_status_bar()
        self._build_playback_timer()
        self._connect_engine()
        self.reset_dock_layout()

        # Live pre-stepped startup: reset -> 1 OpenDSS/ONNX step -> paused.
        self.engine.initialize("ieee13", "scenario_a")
        self.engine.step_simulation(1)
        self.engine.pause_playback()
        self.switch_to_screen("Digital Twin")

    # ------------------------------ menus ---------------------------------- #
    def _build_menus(self) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("&File")
        self.action_ieee13 = QAction("Switch to IEEE 13", self)
        self.action_ieee13.triggered.connect(
            lambda _checked=False: self.switch_feeder("ieee13")
        )
        file_menu.addAction(self.action_ieee13)
        self.action_ieee123 = QAction("Switch to IEEE 123", self)
        self.action_ieee123.triggered.connect(
            lambda _checked=False: self.switch_feeder("ieee123")
        )
        file_menu.addAction(self.action_ieee123)
        file_menu.addSeparator()
        self.action_export_report = QAction("Export Report…", self)
        self.action_export_report.triggered.connect(
            lambda _checked=False: self.switch_to_screen("Reports")
        )
        file_menu.addAction(self.action_export_report)
        file_menu.addSeparator()
        self.action_quit = QAction("Quit", self)
        self.action_quit.triggered.connect(lambda _checked=False: self.close())
        file_menu.addAction(self.action_quit)

        sim_menu = menu_bar.addMenu("&Simulation")
        self.action_start = QAction("Start", self)
        self.action_start.triggered.connect(
            lambda _checked=False: self.start_playback()
        )
        sim_menu.addAction(self.action_start)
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

        self.view_menu = menu_bar.addMenu("&View")

        tools_menu = menu_bar.addMenu("&Tools")
        self.gateway_action = QAction(
            "Start Optional Local Ecrio API Gateway (localhost:8000)", self
        )
        self.gateway_action.setCheckable(True)
        self.gateway_action.toggled.connect(self._toggle_gateway)
        tools_menu.addAction(self.gateway_action)
        self.action_open_handbook = QAction("Open Handbook Folder", self)
        self.action_open_handbook.triggered.connect(
            lambda _checked=False: self.open_handbook_folder()
        )
        tools_menu.addAction(self.action_open_handbook)

        help_menu = menu_bar.addMenu("&Help")
        self.action_about = QAction(
            "About GRIDMIND — Software-Only & Safety Boundaries", self
        )
        self.action_about.triggered.connect(
            lambda _checked=False: self.show_about_dialog()
        )
        help_menu.addAction(self.action_about)

    # ------------------------------ toolbar -------------------------------- #
    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Simulation Controls", self)
        toolbar.setObjectName("ControlToolbar")
        toolbar.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)
        self.control_toolbar = toolbar

        toolbar.addWidget(QLabel("Feeder:"))
        self.feeder_combo = QComboBox()
        self.feeder_combo.addItem("IEEE 13", "ieee13")
        self.feeder_combo.addItem("IEEE 123", "ieee123")
        toolbar.addWidget(self.feeder_combo)
        toolbar.addWidget(QLabel("Scenario:"))
        self.scenario_combo = QComboBox()
        self.scenario_combo.addItem("Scenario A — Thermal", "scenario_a")
        self.scenario_combo.addItem("Scenario B — FLISR", "scenario_b")
        self.scenario_combo.addItem("Scenario C — Solar + NTL", "scenario_c")
        toolbar.addWidget(self.scenario_combo)
        toolbar.addSeparator()

        self.start_button = QPushButton("▶ Start")
        self.pause_button = QPushButton("⏸ Pause")
        self.step1_button = QPushButton("⏭ +1")
        self.step4_button = QPushButton("⏩ +4")
        self.reset_button = QPushButton("↺ Reset")
        for button in (
            self.start_button,
            self.pause_button,
            self.step1_button,
            self.step4_button,
            self.reset_button,
        ):
            toolbar.addWidget(button)
        self.start_button.clicked.connect(
            lambda _checked=False: self.start_playback()
        )
        self.pause_button.clicked.connect(
            lambda _checked=False: self.pause_playback()
        )
        self.step1_button.clicked.connect(
            lambda _checked=False: self.engine.step_simulation(1)
        )
        self.step4_button.clicked.connect(
            lambda _checked=False: self.engine.step_simulation(4)
        )
        self.reset_button.clicked.connect(
            lambda _checked=False: self.reset_simulation()
        )
        toolbar.addWidget(QLabel("Speed:"))
        self.speed_combo = QComboBox()
        for label, value in (
            ("1x", 1.0),
            ("2x", 2.0),
            ("5x", 5.0),
            ("10x", 10.0),
        ):
            self.speed_combo.addItem(label, value)
        toolbar.addWidget(self.speed_combo)
        toolbar.addSeparator()

        self.status_pill = PillLabel("IDLE", color=TEXT_SECONDARY)
        self.onnx_pill = PillLabel("8/8 ONNX", color=ACCENT)
        self.edge_pill = PillLabel("EDGE: ONLINE", color=ENERGIZED_NORMAL)
        toolbar.addWidget(self.status_pill)
        toolbar.addWidget(self.onnx_pill)
        toolbar.addWidget(self.edge_pill)
        toolbar.addSeparator()
        self.telemetry_label = QLabel(
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN"
        )
        self.telemetry_label.setProperty("role", "mono")
        self.telemetry_label.setFont(mono_font(8, bold=True))
        self.telemetry_label.setStyleSheet(f"color: {ACCENT}; font-weight: 700;")
        toolbar.addWidget(self.telemetry_label)

        self.feeder_combo.currentIndexChanged.connect(
            self._on_feeder_combo_changed
        )
        self.scenario_combo.currentIndexChanged.connect(
            self._on_scenario_combo_changed
        )
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)

    # ------------------------------ central -------------------------------- #
    def _build_central_area(self) -> None:
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)

        self.error_banner = QLabel("")
        self.error_banner.setProperty("role", "errorBanner")
        self.error_banner.setFont(mono_font(8))
        self.error_banner.setWordWrap(True)
        self.error_banner.setVisible(False)
        central_layout.addWidget(self.error_banner)

        self.alarm_ticker = AlarmTickerBar()
        central_layout.addWidget(self.alarm_ticker)

        body = QSplitter(Qt.Orientation.Horizontal)
        self.nav_list = QListWidget()
        self.nav_list.setObjectName("NavList")
        self.nav_list.setFixedWidth(196)
        self.nav_list.addItems(list(self.SCREEN_ORDER))
        body.addWidget(self.nav_list)

        self.screen_stack = QStackedWidget()
        self.overview_screen = OverviewScreen(self.engine)
        self.digital_twin_screen = DigitalTwinScreen(self.engine)
        self.transformer_screen = TransformerScreen(self.engine)
        self.fault_screen = FaultScreen(self.engine)
        self.renewable_screen = RenewableScreen(self.engine)
        self.state_estimation_screen = StateEstimationScreen(self.engine)
        self.energy_loss_screen = EnergyLossScreen(self.engine)
        self.scenario_lab_screen = ScenarioLabScreen(self.engine)
        self.reports_screen = ReportsScreen(self.engine)
        self.screen_order = list(self.SCREEN_ORDER)
        self.screens: dict[str, BaseScreen] = {
            "Overview": self.overview_screen,
            "Digital Twin": self.digital_twin_screen,
            "Transformer Analytics": self.transformer_screen,
            "Fault Management": self.fault_screen,
            "Renewable Management": self.renewable_screen,
            "Grid State Estimation": self.state_estimation_screen,
            "Energy Intelligence": self.energy_loss_screen,
            "Scenario Laboratory": self.scenario_lab_screen,
            "Reports": self.reports_screen,
        }
        for name in self.SCREEN_ORDER:
            self.screen_stack.addWidget(self.screens[name])
        body.addWidget(self.screen_stack)
        body.setStretchFactor(1, 1)
        body.setSizes([196, 1300])
        central_layout.addWidget(body, 1)
        self.setCentralWidget(central)

        self.nav_list.currentRowChanged.connect(self._on_nav_changed)
        self.nav_list.setCurrentRow(self.SCREEN_ORDER.index("Digital Twin"))
        self.screen_stack.setCurrentIndex(
            self.SCREEN_ORDER.index("Digital Twin")
        )
        self.digital_twin_screen.sld_view.asset_selected.connect(
            self._on_asset_selected
        )
        self.fault_screen.mini_sld.asset_selected.connect(
            self._on_asset_selected
        )

    # ------------------------------- docks --------------------------------- #
    def _build_docks(self) -> None:
        self.inspector_dock = QDockWidget("Asset Inspector", self)
        self.inspector_dock.setObjectName("AssetInspectorDock")
        inspector_widget = QWidget()
        inspector_layout = QVBoxLayout(inspector_widget)
        inspector_layout.setContentsMargins(8, 8, 8, 8)
        inspector_layout.setSpacing(6)
        self.inspector_title = QLabel("Select an asset on the Digital Twin SLD")
        self.inspector_title.setProperty("role", "cardTitle")
        self.inspector_title.setWordWrap(True)
        inspector_layout.addWidget(self.inspector_title)
        self.inspector_status_pill = PillLabel(
            "NO ASSET SELECTED", color=TEXT_SECONDARY
        )
        inspector_layout.addWidget(self.inspector_status_pill)
        self.inspector_table = QTableWidget()
        configure_table(self.inspector_table, ["Property", "Value"])
        self.inspector_table.setMinimumWidth(330)
        self.inspector_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.inspector_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.inspector_table.horizontalHeader().setStretchLastSection(True)
        inspector_layout.addWidget(self.inspector_table, 1)
        self.inspector_dock.setWidget(inspector_widget)
        self.inspector_dock.setMinimumWidth(330)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.inspector_dock)

        self.events_dock = QDockWidget("Live Events & Decisions", self)
        self.events_dock.setObjectName("EventsDecisionsDock")
        events_widget = QWidget()
        events_layout = QVBoxLayout(events_widget)
        events_layout.setContentsMargins(8, 8, 8, 8)
        events_layout.setSpacing(6)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter:"))
        self.events_filter_combo = QComboBox()
        self.events_filter_combo.addItems(
            [
                "ALL",
                "ALERTS",
                "DIRECTIVES",
                "M1→M3",
                "M4→M1/M3/M5",
                "M2→M1/M3",
                "M3→M5",
            ]
        )
        filter_row.addWidget(self.events_filter_combo, 1)
        events_layout.addLayout(filter_row)
        self.events_table = QTableWidget()
        configure_table(
            self.events_table,
            ["Time", "Event / Cross-Module Directive"],
        )
        self.events_table.setMinimumWidth(340)
        self.events_table.setWordWrap(True)
        self.events_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.events_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Fixed
        )
        self.events_table.setColumnWidth(0, 64)
        self.events_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.events_table.horizontalHeader().setStretchLastSection(True)
        events_layout.addWidget(self.events_table, 1)
        self.events_dock.setWidget(events_widget)
        self.events_dock.setMinimumWidth(340)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.events_dock)
        self.splitDockWidget(
            self.inspector_dock,
            self.events_dock,
            Qt.Orientation.Vertical,
        )

        self.timeline_scrubber = TimelineScrubber()
        self.timeline_dock = QDockWidget("Interactive Timeline Scrubber", self)
        self.timeline_dock.setObjectName("TimelineScrubberDock")
        self.timeline_dock.setWidget(self.timeline_scrubber)
        self.addDockWidget(
            Qt.DockWidgetArea.BottomDockWidgetArea, self.timeline_dock
        )
        self.timeline_scrubber.step_selected.connect(self._on_scrub_step)
        self.events_filter_combo.currentTextChanged.connect(
            lambda _text: self._refresh_events_dock()
        )

        # View menu actions (dock toggles + reset layout).
        for dock in (self.inspector_dock, self.events_dock, self.timeline_dock):
            action = dock.toggleViewAction()
            if action is not None:
                self.view_menu.addAction(action)
        self.view_menu.addSeparator()
        self.action_reset_docks = QAction("Reset Dock Layout", self)
        self.action_reset_docks.triggered.connect(
            lambda _checked=False: self.reset_dock_layout()
        )
        self.view_menu.addAction(self.action_reset_docks)

    def _build_status_bar(self) -> None:
        self.statusBar().showMessage(
            "GRIDMIND Desktop ready — REAL-TIME SIMULATED TELEMETRY — software-only digital twin"
        )

    def _build_playback_timer(self) -> None:
        self.playback_timer = QTimer(self)
        self.playback_timer.setInterval(1500)
        self.playback_timer.timeout.connect(self._on_playback_tick)

    def _connect_engine(self) -> None:
        self.engine.snapshot_ready.connect(self._on_snapshot)
        self.engine.action_completed.connect(self._on_action_completed)
        self.engine.error_occurred.connect(self._on_error)

    # ------------------------------ actions -------------------------------- #
    def switch_feeder(self, feeder_id: str) -> None:
        """Switch the active IEEE feeder (resets simulation)."""
        index = self.feeder_combo.findData(feeder_id)
        if index >= 0:
            self.feeder_combo.setCurrentIndex(index)

    def switch_scenario(self, scenario_id: str) -> None:
        """Switch the active scenario (resets simulation)."""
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
        interval = max(200, int(1500.0 / max(0.1, self._playback_speed)))
        self.playback_timer.setInterval(interval)

    def start_playback(self) -> None:
        """Start playback and auto-step timer."""
        self.engine.start_playback()
        if not self.playback_timer.isActive():
            self._update_timer_interval()
            self.playback_timer.start()

    def pause_playback(self) -> None:
        """Pause playback and stop auto-step timer."""
        self.playback_timer.stop()
        self.engine.pause_playback()

    def reset_simulation(self) -> None:
        """Reset simulation for the currently selected feeder / scenario."""
        self.playback_timer.stop()
        self.engine.reset_simulation(
            self._current_feeder_id(), self._current_scenario_id()
        )

    def _on_playback_tick(self) -> None:
        if (
            self.last_bundle is not None
            and self.last_bundle.simulation.status == "RUNNING"
        ):
            self.engine.step_simulation(1)

    def switch_to_screen(self, name: str) -> bool:
        """Navigate the 9-screen stack by screen name."""
        if name not in self.screens:
            return False
        index = self.SCREEN_ORDER.index(name)
        self.nav_list.setCurrentRow(index)
        self.screen_stack.setCurrentIndex(index)
        return True

    def _on_nav_changed(self, row: int) -> None:
        if 0 <= row < self.screen_stack.count():
            self.screen_stack.setCurrentIndex(row)

    def _on_scrub_step(self, value: int) -> None:
        self.engine.seek_history_step(value)

    def reset_dock_layout(self) -> None:
        """Restore default dock visibility and placement."""
        for dock in (self.inspector_dock, self.events_dock, self.timeline_dock):
            dock.setVisible(True)
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea, self.inspector_dock
        )
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea, self.events_dock
        )
        self.splitDockWidget(
            self.inspector_dock,
            self.events_dock,
            Qt.Orientation.Vertical,
        )
        self.addDockWidget(
            Qt.DockWidgetArea.BottomDockWidgetArea, self.timeline_dock
        )
        self.resizeDocks(
            [self.inspector_dock, self.events_dock],
            [350, 370],
            Qt.Orientation.Horizontal,
        )

    # ----------------------------- snapshots ------------------------------- #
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

        status = simulation.status
        status_colors = {
            "IDLE": TEXT_SECONDARY,
            "RUNNING": ENERGIZED_NORMAL,
            "PAUSED": WARNING_RANGE_A,
            "COMPLETED": ACCENT,
        }
        self.status_pill.set_state(
            status, status_colors.get(status, TEXT_SECONDARY)
        )
        self.onnx_pill.set_state(
            f"{bundle.plugin_count}/8 ONNX",
            ENERGIZED_NORMAL if bundle.plugin_count == 8 else WARNING_RANGE_A,
        )
        if simulation.cloud_connected:
            self.edge_pill.set_state("EDGE: ONLINE", ENERGIZED_NORMAL)
        else:
            self.edge_pill.set_state("EDGE: OFFLINE", WARNING_RANGE_A)
        self.alarm_ticker.set_alerts(bundle.alerts)
        self.timeline_scrubber.update_history(
            bundle.history,
            bundle.replay_index,
            bundle.simulation.total_steps,
        )

        desired_asset = self._selected_asset_id
        if desired_asset is not None and self._find_asset_payload(
            bundle, desired_asset
        ) is None:
            desired_asset = None

        for screen in self.screens.values():
            screen.update_bundle(bundle)
        self._refresh_events_dock()

        if desired_asset is None:
            desired_asset = self._primary_asset_id(bundle)
        if desired_asset is not None:
            self.digital_twin_screen.sld_view.select_asset(desired_asset)
        else:
            self._selected_asset_id = None
            self.inspector_title.setText(
                "Select an asset on the Digital Twin SLD"
            )
            self.inspector_status_pill.set_state(
                "NO ASSET SELECTED", TEXT_SECONDARY
            )
            set_table_rows(self.inspector_table, [])

        if status == "COMPLETED":
            self.playback_timer.stop()
        self.setWindowTitle(
            f"GRIDMIND Desktop v4.0.0 — {bundle.feeder_id.upper()} · "
            f"{bundle.scenario_id} · step {simulation.current_step}/"
            f"{simulation.total_steps} · {status}"
        )

    def _on_action_completed(self, title: str, message: str) -> None:
        self.error_banner.setVisible(False)
        self.statusBar().showMessage(f"{title}: {message}", 12000)

    def _on_error(self, message: str) -> None:
        self.error_banner.setText(f"ENGINE ERROR: {message}")
        self.error_banner.setVisible(True)
        self.statusBar().showMessage(f"Error: {message}", 12000)

    # ----------------------------- inspector ------------------------------- #
    @staticmethod
    def _primary_asset_id(bundle: DesktopStateBundle) -> str | None:
        nodes = list(bundle.topology.nodes)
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

    def _find_asset_payload(
        self, bundle: DesktopStateBundle, asset_id: str
    ) -> dict[str, object] | None:
        for node in bundle.topology.nodes:
            if node.node_id == asset_id:
                return self._node_payload(node)
        for edge in bundle.topology.edges:
            if edge.edge_id == asset_id:
                return self._edge_payload(edge)
        return None

    @staticmethod
    def _node_payload(node: DigitalTwinNode) -> dict[str, object]:
        return {
            "kind": "node",
            "asset_id": node.node_id,
            "asset_type": node.asset_type,
            "label": node.label or node.node_id,
            "status": node.status,
            "voltage_pu": float(node.voltage_pu),
            "loading_pct": float(node.loading_pct),
            "observability_tier": node.observability_tier,
            "inspector_details": dict(node.inspector_details),
        }

    @staticmethod
    def _edge_payload(edge: DigitalTwinEdge) -> dict[str, object]:
        return {
            "kind": "edge",
            "asset_id": edge.edge_id,
            "asset_type": edge.edge_type,
            "label": edge.label or edge.edge_id,
            "edge_type": edge.edge_type,
            "from_node": edge.from_node,
            "to_node": edge.to_node,
            "is_closed": bool(edge.is_closed),
            "loading_pct": float(edge.loading_pct),
            "reverse_power_flow": bool(edge.reverse_power_flow),
            "is_faulted_segment": bool(edge.is_faulted_segment),
            "status": "FAULTED" if edge.is_faulted_segment else "NORMAL",
        }

    def _on_asset_selected(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        asset_id = payload.get("asset_id")
        if not isinstance(asset_id, str):
            return
        self._selected_asset_id = asset_id
        self._populate_inspector(payload)
        if self.inspector_dock.isHidden():
            self.inspector_dock.show()
        self.inspector_dock.raise_()

    def inspect_asset(self, asset_id: str) -> bool:
        """Select and inspect one asset by id on the current topology."""
        payload = self.digital_twin_screen.sld_view.asset_payload(asset_id)
        if payload is None:
            return False
        self.digital_twin_screen.sld_view.select_asset(asset_id)
        return True

    def _populate_inspector(self, payload: dict[str, object]) -> None:
        asset_id = str(payload.get("asset_id", ""))
        kind = str(payload.get("kind", "node"))
        asset_type = str(payload.get("asset_type", ""))
        self.inspector_title.setText(f"Asset Inspector — {asset_id} ({kind})")
        status = str(payload.get("status", "NORMAL"))
        self.inspector_status_pill.set_state(
            f"{asset_id} · {asset_type} · {status}",
            status_color(status),
        )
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
                    ["Voltage (p.u.)", f"{self._as_float(payload.get('voltage_pu'), 0.0):.5f}"],
                    ["Loading (%)", f"{self._as_float(payload.get('loading_pct'), 0.0):.3f}"],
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
                    ["Loading (%)", f"{self._as_float(payload.get('loading_pct'), 0.0):.3f}"],
                    ["Reverse Power Flow", str(payload.get("reverse_power_flow", False))],
                    ["Faulted Segment", str(payload.get("is_faulted_segment", False))],
                ]
            )
        details = payload.get("inspector_details")
        if isinstance(details, dict):
            for key, value in sorted(details.items()):
                rows.append([str(key), self._format_detail_value(value)])
        set_table_rows(self.inspector_table, rows)
        self.inspector_table.resizeRowsToContents()
        self.inspector_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.inspector_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )

    @staticmethod
    def _as_float(value: object, default: float) -> float:
        if isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            return float(value)
        return default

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

    # --------------------------- events dock ------------------------------- #
    def _refresh_events_dock(self) -> None:
        bundle = self.last_bundle
        if bundle is None:
            return
        filter_key = self.events_filter_combo.currentText()
        entries: list[tuple[str, str, str, str]] = []
        include_alerts = filter_key in ("ALL", "ALERTS")
        include_directives = filter_key in ("ALL", "DIRECTIVES") or "→" in filter_key
        if include_alerts:
            for alert in bundle.alerts:
                entries.append(
                    (
                        alert.timestamp_utc.isoformat(),
                        format_timestamp(alert.timestamp_utc),
                        f"ALERT · {alert.source_module.value} · {alert.severity.value}",
                        f"{alert.asset_id}: {alert.summary}",
                    )
                )
        if include_directives:
            for directive in bundle.directives:
                if not self._directive_matches_filter(directive, filter_key):
                    continue
                entries.append(
                    (
                        directive.timestamp.isoformat(),
                        format_timestamp(directive.timestamp),
                        f"DIRECTIVE · {directive.source_module}→{directive.target_module} "
                        f"({directive.loop_code})",
                        f"{directive.action_taken} | {directive.quantified_impact} | "
                        f"channel={directive.ecrio_channel}",
                    )
                )
        entries.sort(key=lambda item: item[0], reverse=True)
        rows = [[item[1], item[2], item[3]] for item in entries[:100]]
        if not rows:
            rows = [
                [
                    "--:--:--",
                    "SYSTEM",
                    "No events for filter — run simulation",
                ]
            ]
        self.events_table.setRowCount(0)
        self.events_table.setRowCount(len(rows))
        for row_index, (time_text, route, summary) in enumerate(rows):
            full_text = f"{route}\n{summary}"
            time_item = QTableWidgetItem(time_text)
            time_item.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            body_item = QTableWidgetItem(full_text)
            body_item.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            body_item.setToolTip(f"{time_text} · {full_text}")
            if "ALERT" in route:
                severity = (
                    route.split("·")[-1].strip() if "·" in route else "WARNING"
                )
                body_item.setForeground(QColor(severity_color(severity)))
            elif "DIRECTIVE" in route:
                body_item.setForeground(QColor(ACCENT))
            self.events_table.setItem(row_index, 0, time_item)
            self.events_table.setItem(row_index, 1, body_item)
        self.events_table.setColumnWidth(0, 64)
        self.events_table.resizeRowsToContents()

    @staticmethod
    def _directive_matches_filter(
        directive: CrossModuleDirective, filter_key: str
    ) -> bool:
        loop = str(directive.loop_code)
        if filter_key == "M1→M3":
            return loop == "M1_TO_M3_THERMAL_RELIEF"
        if filter_key == "M4→M1/M3/M5":
            return loop.startswith("M4_TO_")
        if filter_key == "M2→M1/M3":
            return loop.startswith("M2_TO_")
        if filter_key == "M3→M5":
            return loop.startswith("M3_TO_")
        return True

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
            self.gateway_action.setText(
                "Stop Optional Local Ecrio API Gateway (localhost:8000)"
            )
            self.statusBar().showMessage(
                "Optional Ecrio Open-API gateway starting on http://127.0.0.1:8000/docs",
                10000,
            )
        else:
            if self.gateway_process is not None:
                self.gateway_process.terminate()
                if not self.gateway_process.waitForFinished(2000):
                    self.gateway_process.kill()
            self.gateway_action.setText(
                "Start Optional Local Ecrio API Gateway (localhost:8000)"
            )
            self.statusBar().showMessage(
                "Optional Ecrio Open-API gateway stopped", 8000
            )

    def open_handbook_folder(self) -> None:
        handbook = self.project_root / "docs" / "handbook"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(handbook)))

    def about_text(self) -> str:
        """Return the honest engineering-boundaries About text."""
        return (
            f"GRIDMIND Desktop v4.0.0 — Native Qt {PySide6.__version__} "
            "Engineering Workstation (PySide6 + PyQtGraph)\n\n"
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN\n"
            "Decision support only. Zero physical hardware control; no browser, "
            "no web view, no Electron.\n\n"
            "Safety boundaries:\n"
            "• FLISR: requires_operator_approval=True — OPERATOR APPROVAL REQUIRED "
            "— DO NOT AUTO-EXECUTE. Switching plans are simulated advisory only.\n"
            "• NTL: auto_disconnect=False — AUTO-DISCONNECT: DISABLED (AUDIT ONLY). "
            "No remote consumer disconnection exists.\n"
            "• Integration: GENERIC_OPEN_API_EMULATION; proprietary_sdk_used=False; "
            "no proprietary Ecrio SDK binaries are executed.\n"
            "• Module 1: IEEE C57.91-2011 thermal monitoring and anomaly detection; "
            "no fabricated multi-year RUL claims.\n"
            "• Physics & AI: authoritative OpenDSS three-phase unbalanced power flow, "
            "8 SHA-256 verified ONNX Runtime plugins, HiGHS MILP and WLS state estimation.\n"
            "• Feeders and ONNX model artifacts are immutable and verified."
        )

    def show_about_dialog(self) -> None:
        QMessageBox.about(
            self,
            "About GRIDMIND Desktop — Software-Only & Safety Boundaries",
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
