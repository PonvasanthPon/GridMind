"""GRIDMIND Desktop v6.2.0 — Classic ETAP Light CAD workstation + engineering suite."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import PySide6
from PySide6.QtCore import (
    QProcess,
    QProcessEnvironment,
    QSettings,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.icons import make_brand_logo_pixmap, make_cad_icon
from gridmind.desktop.navigation import NavigationSidebar
from gridmind.desktop.project_store import (
    DisplayOptions,
    GridMindProjectFile,
    ProjectPreferences,
    ProjectStore,
    ProjectStoreError,
    default_project,
)
from gridmind.desktop.screens import (
    EnergyLossScreen,
    FaultScreen,
    LoadFlowScreen,
    OverviewScreen,
    RenewableScreen,
    ReportsScreen,
    ScenarioLabScreen,
    StateEstimationScreen,
    TransformerScreen,
)
from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.search_dialog import AssetSearchDialog
from gridmind.desktop.sld_view import SingleLineDiagramView
from gridmind.desktop.study_results import StudyResultsPanel
from gridmind.desktop.symbol_palette import (
    ProjectExplorerWidget,
    SymbolPaletteWidget,
)
from gridmind.desktop.theme import (
    ACCENT,
    TEXT_PRIMARY,
    build_stylesheet,
    configure_pyqtgraph,
    mono_font,
    ui_font,
)
from gridmind.desktop.tools_dialogs import (
    AIModelManagerDialog,
    DiagnosticsDialog,
    ElectricalCalcDialog,
    KeyboardShortcutsGlossaryDialog,
    PreferencesDialog,
    ProjectPropertiesDialog,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.desktop.workspace_dialogs import (
    APIInspectorDialog,
    DataExplorerDialog,
    DatasetManagerDialog,
    DocumentationDialog,
    EventLogDialog,
    LogViewerDialog,
    ReportCatalogDialog,
    SimulationConfigDialog,
    SimulationHistoryDialog,
)
from gridmind.schemas import ScenarioInjectionRequest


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
        "overview": "Overview",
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
        "overview": "Overview Dashboard",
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
        settings: QSettings | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = (
            project_root
            if project_root is not None
            else Path(__file__).resolve().parents[3]
        ).resolve()
        self.project_store = ProjectStore(settings=settings)
        self.preferences: ProjectPreferences = self.project_store.load_preferences()
        self._current_project: GridMindProjectFile = default_project(self.preferences)
        self._current_project_path: Path | None = None
        self._dirty = False
        self._initializing = True
        self._loading_project = False
        self._snapshot_signature: tuple[object, ...] = ()
        self.unsaved_changes_handler: Callable[[], str] | None = None
        self.search_dialog: AssetSearchDialog | None = None
        self.preferences_dialog: PreferencesDialog | None = None
        self.project_properties_dialog: ProjectPropertiesDialog | None = None
        self.ai_model_manager_dialog: AIModelManagerDialog | None = None
        self.calc_dialog: ElectricalCalcDialog | None = None
        self.diagnostics_dialog: DiagnosticsDialog | None = None
        self.shortcuts_dialog: KeyboardShortcutsGlossaryDialog | None = None
        self.dataset_dialog: DatasetManagerDialog | None = None
        self.data_explorer_dialog: DataExplorerDialog | None = None
        self.event_log_dialog: EventLogDialog | None = None
        self.api_inspector_dialog: APIInspectorDialog | None = None
        self.log_viewer_dialog: LogViewerDialog | None = None
        self.simulation_history_dialog: SimulationHistoryDialog | None = None
        self.simulation_config_dialog: SimulationConfigDialog | None = None
        self.documentation_dialog: DocumentationDialog | None = None
        self.report_catalog_dialog: ReportCatalogDialog | None = None
        self.activity_log: list[str] = []
        self._secondary_windows: list[GridMindMainWindow] = []
        self._recent_actions: list[QAction] = []
        self._recent_display_paths: list[str] = []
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
        self.setWindowIcon(QIcon(make_brand_logo_pixmap(48)))
        self._record_activity("GRIDMIND Desktop startup — Classic ETAP Light CAD")
        self.setWindowTitle(
            "GRIDMIND Power System Workstation v6.2.0 — "
            "[Project: GRIDMIND Project | IEEE 13-Bus Distribution Feeder "
            "- Study: Load Flow]"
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
        self._connect_workspace_signals()
        self.study_results.apply_preferences(self.preferences)
        self.reset_layout()

        # Pre-stepped live startup on the white CAD One-Line Diagram.
        self.engine.initialize("ieee13", "scenario_a")
        self.engine.step_simulation(1)
        self.engine.pause_playback()
        self.switch_study_mode("load_flow")
        self._initializing = False
        self._dirty = False
        self._snapshot_signature = self._current_snapshot_signature()
        self._apply_window_title()
        self._record_activity(
            "Startup complete — IEEE 13 Scenario A pre-stepped to step 1"
        )

    # ----------------------------- icons ----------------------------------- #
    @staticmethod
    def _make_icon(kind: str, size: int = 20) -> QIcon:
        return make_cad_icon(kind, size)

    # ------------------------------ menus ---------------------------------- #
    def _build_menus(self) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("&File")

        self.action_new_project = QAction("New Project", self)
        self.action_new_project.setShortcut(QKeySequence("Ctrl+N"))
        self.action_new_project.triggered.connect(
            lambda _checked=False: self.new_project()
        )
        file_menu.addAction(self.action_new_project)

        self.action_open_project = QAction("Open Project…", self)
        self.action_open_project.setShortcut(QKeySequence("Ctrl+O"))
        self.action_open_project.triggered.connect(
            lambda _checked=False: self.open_project_dialog()
        )
        file_menu.addAction(self.action_open_project)

        self.recent_menu = file_menu.addMenu("Open Recent")
        self._rebuild_recent_menu()

        self.action_save_project = QAction("Save Project", self)
        self.action_save_project.setShortcut(QKeySequence("Ctrl+S"))
        self.action_save_project.triggered.connect(
            lambda _checked=False: self.save_project()
        )
        file_menu.addAction(self.action_save_project)

        self.action_save_project_as = QAction("Save Project As…", self)
        self.action_save_project_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.action_save_project_as.triggered.connect(
            lambda _checked=False: self.save_project_as_dialog()
        )
        file_menu.addAction(self.action_save_project_as)
        self.action_import_project = QAction("Import Project…", self)
        self.action_import_project.triggered.connect(
            lambda _checked=False: self.open_project_dialog()
        )
        file_menu.addAction(self.action_import_project)
        self.action_export_project = QAction("Export Project…", self)
        self.action_export_project.triggered.connect(
            lambda _checked=False: self.save_project_as_dialog()
        )
        file_menu.addAction(self.action_export_project)
        self.action_new_window = QAction("New Window", self)
        self.action_new_window.triggered.connect(
            lambda _checked=False: self.open_new_window()
        )
        file_menu.addAction(self.action_new_window)
        file_menu.addSeparator()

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

        self.action_import_grid_model = QAction("Import Grid Model…", self)
        self.action_import_grid_model.triggered.connect(
            lambda _checked=False: self.import_grid_model_dialog()
        )
        file_menu.addAction(self.action_import_grid_model)
        self.action_export_grid_model = QAction("Export Grid Model…", self)
        self.action_export_grid_model.triggered.connect(
            lambda _checked=False: self.export_grid_model_dialog()
        )
        file_menu.addAction(self.action_export_grid_model)
        self.action_import_dataset = QAction("Import Dataset…", self)
        self.action_import_dataset.triggered.connect(
            lambda _checked=False: self.import_dataset_dialog()
        )
        file_menu.addAction(self.action_import_dataset)
        self.action_export_dataset = QAction("Export Dataset…", self)
        self.action_export_dataset.triggered.connect(
            lambda _checked=False: self.show_dataset_manager()
        )
        file_menu.addAction(self.action_export_dataset)
        file_menu.addSeparator()
        self.action_generate_report = QAction("Generate Report…", self)
        self.action_generate_report.triggered.connect(
            lambda _checked=False: self.switch_study_mode("reports")
        )
        file_menu.addAction(self.action_generate_report)
        self.action_print = QAction("Print Report Preview…", self)
        self.action_print.triggered.connect(
            lambda _checked=False: self.print_report_preview()
        )
        file_menu.addAction(self.action_print)
        file_menu.addSeparator()
        self.action_project_properties = QAction("Project Properties…", self)
        self.action_project_properties.triggered.connect(
            lambda _checked=False: self.show_project_properties_dialog()
        )
        file_menu.addAction(self.action_project_properties)
        self.action_export_report = QAction("Export Report…", self)
        self.action_export_report.triggered.connect(
            lambda _checked=False: self.switch_study_mode("reports")
        )
        file_menu.addAction(self.action_export_report)
        file_menu.addSeparator()
        self.action_quit = QAction("Exit", self)
        self.action_quit.setShortcut(QKeySequence("Ctrl+Q"))
        self.action_quit.triggered.connect(lambda _checked=False: self.close())
        file_menu.addAction(self.action_quit)

        edit_menu = menu_bar.addMenu("&Edit")
        self.action_undo = QAction("Undo", self)
        self.action_undo.setShortcut(QKeySequence("Ctrl+Z"))
        self.action_undo.triggered.connect(lambda _checked=False: self._edit_action("undo"))
        edit_menu.addAction(self.action_undo)
        self.action_redo = QAction("Redo", self)
        self.action_redo.setShortcut(QKeySequence("Ctrl+Y"))
        self.action_redo.triggered.connect(lambda _checked=False: self._edit_action("redo"))
        edit_menu.addAction(self.action_redo)
        edit_menu.addSeparator()
        self.action_cut = QAction("Cut", self)
        self.action_cut.setShortcut(QKeySequence("Ctrl+X"))
        self.action_cut.triggered.connect(lambda _checked=False: self._edit_action("cut"))
        edit_menu.addAction(self.action_cut)
        self.action_copy = QAction("Copy", self)
        self.action_copy.setShortcut(QKeySequence("Ctrl+C"))
        self.action_copy.triggered.connect(lambda _checked=False: self._edit_action("copy"))
        edit_menu.addAction(self.action_copy)
        self.action_paste = QAction("Paste", self)
        self.action_paste.setShortcut(QKeySequence("Ctrl+V"))
        self.action_paste.triggered.connect(lambda _checked=False: self._edit_action("paste"))
        edit_menu.addAction(self.action_paste)
        self.action_delete = QAction("Delete", self)
        self.action_delete.setShortcut(QKeySequence("Delete"))
        self.action_delete.triggered.connect(lambda _checked=False: self._edit_action("delete"))
        edit_menu.addAction(self.action_delete)
        self.action_select_all = QAction("Select All", self)
        self.action_select_all.setShortcut(QKeySequence("Ctrl+A"))
        self.action_select_all.triggered.connect(
            lambda _checked=False: self._edit_action("select_all")
        )
        edit_menu.addAction(self.action_select_all)
        edit_menu.addSeparator()
        self.action_search = QAction("Search…", self)
        self.action_search.triggered.connect(
            lambda _checked=False: self.show_find_dialog()
        )
        edit_menu.addAction(self.action_search)
        self.action_find_equipment = QAction("Find Equipment…", self)
        self.action_find_equipment.setShortcut(QKeySequence("Ctrl+F"))
        self.action_find_equipment.triggered.connect(
            lambda _checked=False: self.show_find_dialog()
        )
        edit_menu.addAction(self.action_find_equipment)
        self.action_find_network_element = QAction("Find Network Element…", self)
        self.action_find_network_element.triggered.connect(
            lambda _checked=False: self.show_find_dialog("Buses")
        )
        edit_menu.addAction(self.action_find_network_element)
        edit_menu.addSeparator()
        self.action_preferences = QAction("Preferences…", self)
        self.action_preferences.setShortcut(QKeySequence("Ctrl+,"))
        self.action_preferences.triggered.connect(
            lambda _checked=False: self.show_preferences_dialog()
        )
        edit_menu.addAction(self.action_preferences)
        edit_menu.addSeparator()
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
        self.action_run = QAction("Run / Resume", self)
        self.action_run.setShortcut(QKeySequence("F5"))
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
        sim_menu.addSeparator()
        self.action_stop = QAction("Stop", self)
        self.action_stop.triggered.connect(
            lambda _checked=False: self.stop_playback()
        )
        sim_menu.addAction(self.action_stop)
        self.action_restart = QAction("Restart", self)
        self.action_restart.triggered.connect(
            lambda _checked=False: self.restart_simulation()
        )
        sim_menu.addAction(self.action_restart)
        self.action_accelerate = QAction("Accelerate", self)
        self.action_accelerate.triggered.connect(
            lambda _checked=False: self.accelerate_simulation()
        )
        sim_menu.addAction(self.action_accelerate)
        sim_menu.addSeparator()
        self.action_scenario_parameters = QAction("Scenario Parameters…", self)
        self.action_scenario_parameters.triggered.connect(
            lambda _checked=False: self.show_simulation_config()
        )
        sim_menu.addAction(self.action_scenario_parameters)
        self.action_simulation_config = QAction("Simulation Configuration…", self)
        self.action_simulation_config.triggered.connect(
            lambda _checked=False: self.show_simulation_config()
        )
        sim_menu.addAction(self.action_simulation_config)
        self.action_simulation_history = QAction("Simulation History…", self)
        self.action_simulation_history.triggered.connect(
            lambda _checked=False: self.show_simulation_history()
        )
        sim_menu.addAction(self.action_simulation_history)

        view_menu = menu_bar.addMenu("&View")
        self.view_navigation_actions: dict[str, QAction] = {}
        for key, title in (
            ("overview", "Dashboard / Overview"),
            ("load_flow", "Digital Twin (One-Line)"),
            ("thermal", "Transformer Analytics"),
            ("energy_loss", "Energy Loss Intelligence"),
            ("scenario_lab", "Scenario Laboratory"),
            ("reports", "Reports"),
        ):
            nav_action = QAction(title, self)
            nav_action.triggered.connect(
                lambda _checked=False, mode_key=key: self.switch_study_mode(mode_key)
            )
            view_menu.addAction(nav_action)
            self.view_navigation_actions[key] = nav_action
        for key, title in (
            ("flisr", "Fault Management"),
            ("microgrid", "Renewable Management"),
            ("state_est", "Grid State Estimation"),
        ):
            nav_action = QAction(title, self)
            nav_action.triggered.connect(
                lambda _checked=False, mode_key=key: self.switch_study_mode(mode_key)
            )
            view_menu.addAction(nav_action)
            self.view_navigation_actions[key] = nav_action
        self.action_view_event_log = QAction("Event Log / Alert Centre", self)
        self.action_view_event_log.triggered.connect(
            lambda _checked=False: self.show_event_log()
        )
        view_menu.addAction(self.action_view_event_log)
        self.action_view_model_explorer = QAction("Model Explorer / Data Inspector", self)
        self.action_view_model_explorer.triggered.connect(
            lambda _checked=False: self.show_data_explorer()
        )
        view_menu.addAction(self.action_view_model_explorer)
        view_menu.addSeparator()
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
        view_menu.addSeparator()
        self.action_zoom_in = QAction("Zoom In", self)
        self.action_zoom_in.setShortcuts(
            [QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")]
        )
        self.action_zoom_in.triggered.connect(
            lambda _checked=False: self.sld_view.zoom_in()
        )
        view_menu.addAction(self.action_zoom_in)
        self.action_zoom_out = QAction("Zoom Out", self)
        self.action_zoom_out.setShortcut(QKeySequence("Ctrl+-"))
        self.action_zoom_out.triggered.connect(
            lambda _checked=False: self.sld_view.zoom_out()
        )
        view_menu.addAction(self.action_zoom_out)
        self.action_zoom_fit = QAction("Fit to Screen", self)
        self.action_zoom_fit.setShortcut(QKeySequence("Ctrl+0"))
        self.action_zoom_fit.triggered.connect(
            lambda _checked=False: self.sld_view.fit_to_view()
        )
        view_menu.addAction(self.action_zoom_fit)
        self.action_fullscreen = QAction("Full-Screen Workspace", self)
        self.action_fullscreen.setCheckable(True)
        self.action_fullscreen.setShortcut(QKeySequence("F11"))
        self.action_fullscreen.toggled.connect(self._toggle_fullscreen)
        view_menu.addAction(self.action_fullscreen)

        tools_menu = menu_bar.addMenu("&Tools")
        self.action_dataset_manager = QAction("Dataset Manager…", self)
        self.action_dataset_manager.triggered.connect(
            lambda _checked=False: self.show_dataset_manager()
        )
        tools_menu.addAction(self.action_dataset_manager)
        self.action_model_inspector = QAction("AI Model Inspector…", self)
        self.action_model_inspector.triggered.connect(
            lambda _checked=False: self.show_ai_model_manager()
        )
        tools_menu.addAction(self.action_model_inspector)
        self.action_data_inspector = QAction("Data Inspector / Explorer…", self)
        self.action_data_inspector.triggered.connect(
            lambda _checked=False: self.show_data_explorer()
        )
        tools_menu.addAction(self.action_data_inspector)
        self.action_network_model_editor = QAction("Network Model Editor…", self)
        self.action_network_model_editor.triggered.connect(
            lambda _checked=False: self.show_network_model_editor()
        )
        tools_menu.addAction(self.action_network_model_editor)
        self.action_parameter_editor = QAction("Parameter Editor…", self)
        self.action_parameter_editor.triggered.connect(
            lambda _checked=False: self.show_simulation_config()
        )
        tools_menu.addAction(self.action_parameter_editor)
        self.action_equation_calculator = QAction("Equation Calculator…", self)
        self.action_equation_calculator.triggered.connect(
            lambda _checked=False: self.show_engineering_calc()
        )
        tools_menu.addAction(self.action_equation_calculator)
        self.action_log_viewer = QAction("Log Viewer…", self)
        self.action_log_viewer.triggered.connect(
            lambda _checked=False: self.show_log_viewer()
        )
        tools_menu.addAction(self.action_log_viewer)
        self.action_api_inspector = QAction("API Inspector…", self)
        self.action_api_inspector.triggered.connect(
            lambda _checked=False: self.show_api_inspector()
        )
        tools_menu.addAction(self.action_api_inspector)
        tools_menu.addSeparator()
        self.action_ai_model_manager = QAction("AI Model Manager…", self)
        self.action_ai_model_manager.triggered.connect(
            lambda _checked=False: self.show_ai_model_manager()
        )
        tools_menu.addAction(self.action_ai_model_manager)
        self.action_engineering_calc = QAction(
            "Electrical Calculation & Unit Toolkit…", self
        )
        self.action_engineering_calc.triggered.connect(
            lambda _checked=False: self.show_engineering_calc()
        )
        tools_menu.addAction(self.action_engineering_calc)
        self.action_diagnostics = QAction("Validation & System Diagnostics…", self)
        self.action_diagnostics.triggered.connect(
            lambda _checked=False: self.show_diagnostics()
        )
        tools_menu.addAction(self.action_diagnostics)
        tools_menu.addSeparator()
        self.gateway_action = QAction(
            "Start/Stop Optional Local Ecrio API Gateway", self
        )
        self.gateway_action.setCheckable(True)
        self.gateway_action.toggled.connect(self._toggle_gateway)
        tools_menu.addAction(self.gateway_action)

        reports_menu = menu_bar.addMenu("&Reports")
        self.report_menu_actions: dict[str, QAction] = {}
        for key, label, scope in (
            ("operational", "Operational Summary Report", "unified"),
            ("transformer", "Transformer Report", "m1_transformer"),
            ("fault", "Fault Report", "m2_fault_flisr"),
            ("renewable", "Renewable Report", "m3_microgrid"),
            ("state_est", "State Estimation Report", "m4_state_estimation"),
            ("energy_loss", "Energy Loss Report", "m5_ntl_accounting"),
            ("simulation", "Simulation Report", "unified"),
            ("comparative", "Comparative Analysis", "unified"),
        ):
            action = QAction(label, self)
            action.triggered.connect(
                lambda _checked=False, selected_scope=scope: self.open_report_scope(
                    selected_scope
                )
            )
            reports_menu.addAction(action)
            self.report_menu_actions[key] = action
        reports_menu.addSeparator()
        self.action_report_catalog = QAction("Report Catalogue / Custom Builder…", self)
        self.action_report_catalog.triggered.connect(
            lambda _checked=False: self.show_report_catalog()
        )
        reports_menu.addAction(self.action_report_catalog)

        help_menu = menu_bar.addMenu("&Help")
        self.action_user_manual = QAction("User Manual", self)
        self.action_user_manual.triggered.connect(
            lambda _checked=False: self.show_documentation("User Manual")
        )
        help_menu.addAction(self.action_user_manual)
        self.action_technical_docs = QAction("Technical Documentation", self)
        self.action_technical_docs.triggered.connect(
            lambda _checked=False: self.show_documentation("Technical Documentation")
        )
        help_menu.addAction(self.action_technical_docs)
        self.action_shortcuts_glossary = QAction(
            "Keyboard Shortcuts & Engineering Glossary…", self
        )
        self.action_shortcuts_glossary.triggered.connect(
            lambda _checked=False: self.show_shortcuts_glossary()
        )
        help_menu.addAction(self.action_shortcuts_glossary)
        self.action_version_info = QAction("Version Information", self)
        self.action_version_info.triggered.connect(
            lambda _checked=False: self.show_documentation("Version History")
        )
        help_menu.addAction(self.action_version_info)
        self.action_help_diagnostics = QAction("System Diagnostics…", self)
        self.action_help_diagnostics.triggered.connect(
            lambda _checked=False: self.show_diagnostics()
        )
        help_menu.addAction(self.action_help_diagnostics)
        help_menu.addSeparator()
        self.action_about = QAction("About GRIDMIND", self)
        self.action_about.triggered.connect(
            lambda _checked=False: self.show_about_dialog()
        )
        help_menu.addAction(self.action_about)

    def _rebuild_recent_menu(self) -> None:
        self.recent_menu.clear()
        self._recent_actions = []
        self._recent_display_paths = self.project_store.recent_projects()
        if not self._recent_display_paths:
            empty = self.recent_menu.addAction("No recent projects")
            empty.setEnabled(False)
        else:
            for path_text in self._recent_display_paths:
                path = Path(path_text)
                action = QAction(f"{path.name} — {path.parent}", self)
                action.setToolTip(path_text)
                action.setStatusTip(f"Open {path_text}")
                action.triggered.connect(
                    lambda _checked=False, candidate=path_text: self.open_project_path(
                        candidate
                    )
                )
                self.recent_menu.addAction(action)
                self._recent_actions.append(action)
        self.recent_menu.addSeparator()
        self.recent_clear_action = self.recent_menu.addAction("Clear Recent")
        self.recent_clear_action.triggered.connect(
            lambda _checked=False: self.clear_recent_projects()
        )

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
        study_mode: bool = False,
    ) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setProperty("studyMode", "true" if study_mode else "false")
        button.setIcon(self._make_icon(icon_kind, 20))
        button.setIconSize(QSize(20, 20))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setCheckable(checkable)
        if checkable:
            button.setChecked(checked)
        button_font = ui_font(7)
        button.setFont(button_font)
        metrics = QFontMetrics(button_font)
        width = max(50, min(60, metrics.horizontalAdvance(text) + 4))
        button.setFixedSize(width, 42)
        button.clicked.connect(lambda _checked=False: callback())
        toolbar.addWidget(button)
        return button

    def _build_ribbon(self) -> None:
        toolbar = QToolBar("Engineering Ribbon", self)
        toolbar.setObjectName("RibbonToolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(20, 20))
        toolbar.setContentsMargins(0, 0, 0, 0)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)
        self.ribbon_toolbar = toolbar

        # Group 1 — Case & Feeder
        feeder_label = QLabel("Feeder")
        feeder_label.setFont(ui_font(7))
        feeder_label.setFixedWidth(QFontMetrics(ui_font(7)).horizontalAdvance("Feeder") + 4)
        toolbar.addWidget(feeder_label)
        self.feeder_combo = QComboBox()
        self.feeder_combo.setFixedWidth(88)
        self.feeder_combo.addItem("IEEE 13", "ieee13")
        self.feeder_combo.addItem("IEEE 123", "ieee123")
        toolbar.addWidget(self.feeder_combo)
        scenario_label = QLabel("Scenario")
        scenario_label.setFont(ui_font(7))
        scenario_label.setFixedWidth(
            QFontMetrics(ui_font(7)).horizontalAdvance("Scenario") + 4
        )
        toolbar.addWidget(scenario_label)
        self.scenario_combo = QComboBox()
        self.scenario_combo.setFixedWidth(108)
        self.scenario_combo.addItem("Scenario A", "scenario_a")
        self.scenario_combo.addItem("Scenario B", "scenario_b")
        self.scenario_combo.addItem("Scenario C", "scenario_c")
        toolbar.addWidget(self.scenario_combo)
        toolbar.addSeparator()

        # Group 2 — Playback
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
        speed_label = QLabel("Speed")
        speed_label.setFont(ui_font(7))
        speed_label.setFixedWidth(QFontMetrics(ui_font(7)).horizontalAdvance("Speed") + 4)
        toolbar.addWidget(speed_label)
        self.speed_combo = QComboBox()
        self.speed_combo.setFixedWidth(58)
        for label, value in (("1x", 1.0), ("2x", 2.0), ("5x", 5.0), ("10x", 10.0)):
            self.speed_combo.addItem(label, value)
        toolbar.addWidget(self.speed_combo)
        toolbar.addSeparator()

        # Group 3 — CAD View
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

        # Group 4 — Study Modes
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
                study_mode=True,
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
        self.navigation_sidebar = NavigationSidebar()
        self.left_tabs.addTab(self.symbol_palette, "Symbols")
        self.left_tabs.addTab(self.project_explorer, "Explorer")
        self.left_tabs.addTab(self.navigation_sidebar, "Navigator")
        self.left_tabs.setUsesScrollButtons(False)
        self.left_tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.left_tabs.tabBar().setExpanding(True)
        self.left_tabs.tabBar().setUsesScrollButtons(False)
        self.left_tabs.setTabToolTip(0, "IEEE Electrical Symbol Palette")
        self.left_tabs.setTabToolTip(1, "Feeder / Substation / Asset Explorer")
        self.left_tabs.setTabToolTip(2, "GRIDMIND Workspace Navigator")
        self.left_dock.setWindowTitle("Workspace Sidebar")
        self.left_dock.setWidget(self.left_tabs)
        self.left_dock.setMinimumWidth(205)
        self.left_dock.setMaximumWidth(235)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.left_dock)
        self.symbol_palette.symbol_selected.connect(self._on_symbol_selected)
        self.project_explorer.asset_selected.connect(
            self._on_tree_asset_selected
        )
        self.navigation_sidebar.destination_selected.connect(
            self._on_navigation_destination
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
        self.overview_screen = OverviewScreen(self.engine)
        self.load_flow_screen = LoadFlowScreen(self.engine)
        self.transformer_screen = TransformerScreen(self.engine)
        self.fault_screen = FaultScreen(self.engine)
        self.renewable_screen = RenewableScreen(self.engine)
        self.state_estimation_screen = StateEstimationScreen(self.engine)
        self.energy_loss_screen = EnergyLossScreen(self.engine)
        self.scenario_lab_screen = ScenarioLabScreen(self.engine)
        self.reports_screen = ReportsScreen(self.engine)
        self.study_panes: dict[str, BaseScreen] = {
            "overview": self.overview_screen,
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
        self.study_stack.addWidget(self.study_panes["overview"])
        self.navigation_sidebar.select_destination("digital_twin")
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
        self.connection_label = QLabel("Internal Services: —")
        self.connection_label.setFont(mono_font(8))
        status.addPermanentWidget(self.connection_label)
        self.notification_label = QLabel("Notifications: 0 alerts")
        self.notification_label.setFont(mono_font(8))
        status.addPermanentWidget(self.notification_label)
        self.system_time_label = QLabel("System: --:--:--")
        self.system_time_label.setFont(mono_font(8))
        status.addPermanentWidget(self.system_time_label)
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
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self._update_system_clock)
        self.clock_timer.start()
        self._update_system_clock()

    def _update_system_clock(self) -> None:
        self.system_time_label.setText(
            f"System: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )

    def _build_playback_timer(self) -> None:
        self.playback_timer = QTimer(self)
        self.playback_timer.setInterval(1500)
        self.playback_timer.timeout.connect(self._on_playback_tick)

    def _connect_engine(self) -> None:
        self.engine.snapshot_ready.connect(self._on_snapshot)
        self.engine.action_completed.connect(self._on_action_completed)
        self.engine.error_occurred.connect(self._on_error)

    def _connect_workspace_signals(self) -> None:
        self.study_results.locate_asset_requested.connect(self.locate_asset)
        self.study_results.alarms_changed.connect(self._on_alarms_changed)
        self.study_results.status_message.connect(
            lambda message: self.statusBar().showMessage(message, 6000)
        )
        self.sld_view.asset_inspect_requested.connect(self._on_inspect_requested)
        self.sld_view.asset_zoom_requested.connect(self.locate_asset)
        self.sld_view.inject_overload_requested.connect(self._inject_asset_overload)
        self.sld_view.inject_fault_requested.connect(self._inject_bus_fault)
        self.sld_view.find_equipment_requested.connect(self.show_find_dialog)
        self.sld_view.view_option_changed.connect(self._on_view_option_changed)

    # ----------------------- project / dirty lifecycle ---------------------- #
    def _current_snapshot_signature(self) -> tuple[object, ...]:
        bundle = self.last_bundle
        if bundle is None:
            return ()
        return (
            bundle.feeder_id,
            bundle.scenario_id,
            bundle.simulation.current_step,
            bundle.simulation.status,
            bundle.simulation.speed_multiplier,
            len(bundle.simulation.active_injections),
            len(bundle.history),
            bundle.replay_index,
            len(bundle.alerts),
        )

    def mark_dirty(self) -> None:
        """Mark the current project modified and star the window title."""
        if self._initializing or self._loading_project:
            return
        if not self._dirty:
            self._dirty = True
            self._apply_window_title()

    @property
    def is_dirty(self) -> bool:
        return bool(self._dirty)

    @property
    def current_project_path(self) -> Path | None:
        return self._current_project_path

    @property
    def current_project(self) -> GridMindProjectFile:
        return self._current_project

    def _apply_window_title(self) -> None:
        bundle = self.last_bundle
        feeder_id = (
            bundle.feeder_id
            if bundle is not None
            else self._current_project.feeder_id
        )
        feeder_title = self._feeder_title(feeder_id)
        label = self.STUDY_LABELS.get(self.current_study_mode, "Load Flow")
        star = "* " if self._dirty else ""
        project_name = self._current_project.project_name
        self.setWindowTitle(
            f"{star}GRIDMIND Power System Workstation v6.2.0 — "
            f"[Project: {project_name} | {feeder_title} - Study: {label}]"
        )

    def _sync_project_from_workspace(self) -> GridMindProjectFile:
        bundle = self.last_bundle
        if bundle is not None:
            feeder_id = bundle.feeder_id
            scenario_id = bundle.scenario_id
            playback_speed = float(bundle.simulation.speed_multiplier)
            current_step = int(bundle.simulation.current_step)
        else:
            feeder_id = self._current_feeder_id()
            scenario_id = self._current_scenario_id()
            playback_speed = float(self._playback_speed)
            current_step = 0
        options = DisplayOptions(
            show_grid_dots=bool(self.sld_view.options.show_grid_dots),
            voltage_contour=bool(self.sld_view.options.voltage_contour),
            show_telemetry_labels=bool(self.sld_view.options.show_labels),
        )
        return self._current_project.model_copy(
            update={
                "feeder_id": feeder_id,
                "scenario_id": scenario_id,
                "playback_speed": playback_speed,
                "current_step": current_step,
                "study_mode": self.current_study_mode,
                "display_options": options,
                "preferences": self.preferences,
                "acknowledged_alarm_ids": sorted(
                    self.study_results.acknowledged_alarm_ids
                ),
                "resolved_alarm_ids": sorted(self.study_results.resolved_alarm_ids),
            }
        )

    def _apply_project(
        self, project: GridMindProjectFile, path: Path | None
    ) -> None:
        self._loading_project = True
        try:
            self._current_project = project.model_copy(deep=True)
            self._current_project_path = path
            self.preferences = project.preferences
            self.project_store.save_preferences(project.preferences)
            self.study_results.apply_preferences(project.preferences)
            self.study_results.set_alarm_state(
                project.acknowledged_alarm_ids, project.resolved_alarm_ids
            )
            self._set_grid_dots(project.display_options.show_grid_dots)
            self._set_contour(project.display_options.voltage_contour)
            self._set_labels(project.display_options.show_telemetry_labels)
            self._updating_toolbar = True
            try:
                feeder_index = self.feeder_combo.findData(project.feeder_id)
                if feeder_index >= 0:
                    self.feeder_combo.setCurrentIndex(feeder_index)
                scenario_index = self.scenario_combo.findData(project.scenario_id)
                if scenario_index >= 0:
                    self.scenario_combo.setCurrentIndex(scenario_index)
                speed_index = self.speed_combo.findData(float(project.playback_speed))
                if speed_index >= 0:
                    self.speed_combo.setCurrentIndex(speed_index)
            finally:
                self._updating_toolbar = False
            self._playback_speed = float(project.playback_speed)
            self.engine.reset_simulation(project.feeder_id, project.scenario_id)
            self.engine.set_speed(float(project.playback_speed))
            if project.current_step > 0:
                self.engine.step_simulation(project.current_step)
            if not self.switch_study_mode(project.study_mode):
                self.switch_study_mode("load_flow")
            self.sld_view.fit_to_view()
        finally:
            self._loading_project = False
        self._snapshot_signature = self._current_snapshot_signature()
        self._dirty = False
        self._apply_window_title()

    def _confirm_unsaved_changes(self) -> bool:
        """Return True when safe to proceed; hookable for headless tests."""
        if not self._dirty:
            return True
        if self.unsaved_changes_handler is not None:
            choice = self.unsaved_changes_handler().strip().lower()
        elif QGuiApplication.platformName() in ("offscreen", "minimal"):
            return True
        else:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Unsaved Changes")
            box.setText(
                f"Project '{self._current_project.project_name}' has unsaved changes."
            )
            box.setInformativeText("Save before continuing?")
            save_button = box.addButton(
                "Save", QMessageBox.ButtonRole.AcceptRole
            )
            discard_button = box.addButton(
                "Discard", QMessageBox.ButtonRole.DestructiveRole
            )
            cancel_button = box.addButton(
                "Cancel", QMessageBox.ButtonRole.RejectRole
            )
            box.setDefaultButton(save_button)
            box.setEscapeButton(cancel_button)
            box.exec()
            clicked = box.clickedButton()
            if clicked is save_button:
                choice = "save"
            elif clicked is discard_button:
                choice = "discard"
            else:
                choice = "cancel"
        if choice == "save":
            return self.save_project()
        return choice != "cancel"

    def new_project(self) -> bool:
        """Reset to default IEEE 13 Scenario A state and clear project path."""
        if not self._confirm_unsaved_changes():
            return False
        project = default_project(self.preferences)
        self._apply_project(project, None)
        self.statusBar().showMessage(
            "New project created — IEEE 13 Scenario A default state", 5000
        )
        self._record_activity("Created new .gmd project (IEEE 13 Scenario A)")
        return True

    def open_project_path(self, path: str | Path) -> bool:
        """Validate and load a ``.gmd`` project file into the workspace."""
        if not self._confirm_unsaved_changes():
            return False
        candidate = Path(path).expanduser()
        try:
            project = self.project_store.load_project(candidate)
        except ProjectStoreError as exc:
            self.last_error = str(exc)
            self.statusBar().showMessage(f"OPEN PROJECT FAILED: {exc}", 8000)
            return False
        self._apply_project(project, candidate)
        self.project_store.add_recent_project(candidate)
        self._rebuild_recent_menu()
        self.statusBar().showMessage(f"Opened project {candidate}", 5000)
        self._record_activity(f"Opened project {candidate}")
        return True

    def open_project_dialog(self) -> None:
        filename, _selected = QFileDialog.getOpenFileName(
            self,
            "Open GRIDMIND Project",
            str(Path.home()),
            "GRIDMIND Project (*.gmd);;All Files (*)",
        )
        if filename:
            self.open_project_path(filename)

    def save_project_path(self, path: str | Path) -> bool:
        """Save the current workspace to a ``.gmd`` file and mark clean."""
        dest = Path(path).expanduser()
        if dest.suffix.lower() != ".gmd":
            dest = dest.with_suffix(".gmd")
        project = self._sync_project_from_workspace()
        try:
            saved = self.project_store.save_project(project, dest)
        except ProjectStoreError as exc:
            self.last_error = str(exc)
            self.statusBar().showMessage(f"SAVE PROJECT FAILED: {exc}", 8000)
            return False
        self._current_project = saved
        self._current_project_path = dest.resolve()
        self._dirty = False
        self.project_store.add_recent_project(dest)
        self._rebuild_recent_menu()
        self._apply_window_title()
        self.statusBar().showMessage(f"Project saved → {dest}", 5000)
        self._record_activity(f"Saved project {dest}")
        return True

    def save_project(self) -> bool:
        """Save to the current path or prompt Save As when unsaved."""
        if self._current_project_path is None:
            return self.save_project_as_dialog()
        return self.save_project_path(self._current_project_path)

    def save_project_as_dialog(self) -> bool:
        suggested = self._current_project_path or (
            Path.home() / f"{self._current_project.project_name}.gmd"
        )
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Save GRIDMIND Project As",
            str(suggested),
            "GRIDMIND Project (*.gmd)",
        )
        if not filename:
            return False
        return self.save_project_path(filename)

    def clear_recent_projects(self) -> None:
        self.project_store.clear_recent_projects()
        self._rebuild_recent_menu()

    # ------------------------ dialogs / integrations ----------------------- #
    def show_project_properties_dialog(self) -> ProjectPropertiesDialog:
        bundle = self.last_bundle
        onnx_loaded = bundle.plugin_count if bundle is not None else 8
        dialog = ProjectPropertiesDialog(
            self._current_project,
            project_path=self._current_project_path,
            solver_label="OpenDSS (three-phase unbalanced)",
            onnx_summary=f"{onnx_loaded}/8 SHA-256 VERIFIED",
            parent=self,
        )
        dialog.accepted.connect(
            lambda: self._on_project_properties_accepted(dialog)
        )
        self.project_properties_dialog = dialog
        dialog.open()
        return dialog

    def _on_project_properties_accepted(
        self, dialog: ProjectPropertiesDialog
    ) -> None:
        self._current_project = dialog.updated_project()
        self._apply_window_title()
        self.mark_dirty()
        self.statusBar().showMessage("Project properties updated", 4000)

    def show_preferences_dialog(self) -> PreferencesDialog:
        dialog = PreferencesDialog(
            self.preferences,
            self,
            extended=self.project_store.load_extended_settings(),
        )
        dialog.preferences_changed.connect(self._apply_live_preferences)
        dialog.accepted.connect(lambda: self._on_preferences_accepted(dialog))
        self.preferences_dialog = dialog
        dialog.open()
        self._record_activity("Opened Preferences & System Configuration")
        return dialog

    def _apply_live_preferences(self, value: object) -> None:
        if not isinstance(value, ProjectPreferences):
            return
        self.preferences = value
        self.study_results.apply_preferences(value)

    def _on_preferences_accepted(self, dialog: PreferencesDialog) -> None:
        prefs = dialog.preferences()
        self._apply_live_preferences(prefs)
        self.project_store.save_preferences(prefs)
        extended = dialog.extended_settings()
        self.project_store.save_extended_settings(extended)
        self._current_project = self._current_project.model_copy(
            update={"preferences": prefs}
        )
        speed_index = self.speed_combo.findData(prefs.speed_multiplier)
        if speed_index >= 0:
            self.speed_combo.setCurrentIndex(speed_index)
        if isinstance(extended.get("show_grid_dots"), bool):
            self._set_grid_dots(bool(extended["show_grid_dots"]))
        if isinstance(extended.get("voltage_contour"), bool):
            self._set_contour(bool(extended["voltage_contour"]))
        if isinstance(extended.get("show_telemetry_labels"), bool):
            self._set_labels(bool(extended["show_telemetry_labels"]))
        self.mark_dirty()
        self._record_activity(
            f"Preferences applied — voltage={prefs.voltage_unit}, "
            f"temp={prefs.temp_unit}, precision={prefs.decimal_precision}, "
            f"default_speed={prefs.default_speed}"
        )
        self.statusBar().showMessage(
            f"Preferences applied — voltage={prefs.voltage_unit}, "
            f"temp={prefs.temp_unit}, precision={prefs.decimal_precision}",
            5000,
        )

    def create_search_dialog(
        self, initial_category: str = "All"
    ) -> AssetSearchDialog:
        bundle = self.last_bundle
        return AssetSearchDialog(
            self,
            topology=bundle.topology if bundle is not None else None,
            alerts=bundle.alerts if bundle is not None else (),
            on_select=self.locate_asset,
            initial_category=initial_category,
        )

    def show_find_dialog(self, category: str = "All") -> AssetSearchDialog:
        if self.search_dialog is not None:
            self.search_dialog.close()
        dialog = self.create_search_dialog(category)
        self.search_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        dialog.query_edit.setFocus()
        self._record_activity(f"Opened find equipment dialog (category={category})")
        return dialog

    def show_ai_model_manager(self) -> AIModelManagerDialog:
        dialog = AIModelManagerDialog(self.project_root, self)
        self.ai_model_manager_dialog = dialog
        dialog.open()
        return dialog

    def show_engineering_calc(self) -> ElectricalCalcDialog:
        dialog = ElectricalCalcDialog(self)
        self.calc_dialog = dialog
        dialog.open()
        return dialog

    def show_diagnostics(self) -> DiagnosticsDialog:
        dialog = DiagnosticsDialog(
            self.project_root, self.last_bundle, self.engine, self
        )
        self.diagnostics_dialog = dialog
        dialog.open()
        return dialog

    def show_shortcuts_glossary(self) -> KeyboardShortcutsGlossaryDialog:
        dialog = KeyboardShortcutsGlossaryDialog(self)
        self.shortcuts_dialog = dialog
        dialog.open()
        return dialog

    # -------------------- v6.1 workspace tools & navigation ------------- #
    def _record_activity(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.activity_log.append(f"[{timestamp}] {message}")
        if len(self.activity_log) > 2000:
            del self.activity_log[:-2000]

    def _on_navigation_destination(self, key: str) -> None:
        if key == "overview":
            self.switch_study_mode("overview")
        elif key == "digital_twin":
            self.switch_study_mode("load_flow")
            self.sld_view.fit_to_view()
            self.sld_view.setFocus()
        elif key == "asset_explorer":
            self.left_tabs.setCurrentWidget(self.project_explorer)
            if self._selected_asset_id is not None:
                self.project_explorer.select_asset(self._selected_asset_id)
        elif key == "transformer":
            self.switch_study_mode("thermal")
        elif key == "fault":
            self.switch_study_mode("flisr")
        elif key == "renewable":
            self.switch_study_mode("microgrid")
        elif key == "visibility":
            self.switch_study_mode("state_est")
        elif key == "energy_loss":
            self.switch_study_mode("energy_loss")
        elif key == "scenario_lab":
            self.switch_study_mode("scenario_lab")
        elif key == "simulation_results":
            self.study_results.setVisible(True)
            self.action_toggle_results.setChecked(True)
            self.study_results.select_tab("Bus Results")
        elif key == "alarms":
            self.study_results.setVisible(True)
            self.action_toggle_results.setChecked(True)
            self.study_results.select_tab("Alarms & Warnings")
        elif key == "reports":
            self.switch_study_mode("reports")
        elif key == "datasets":
            self.show_dataset_manager()
        elif key == "ai_models":
            self.show_ai_model_manager()
        elif key == "settings":
            self.show_preferences_dialog()
        self._record_activity(f"Navigator destination: {key}")

    def show_dataset_manager(self) -> DatasetManagerDialog:
        dialog = DatasetManagerDialog(
            self.project_root, self.last_bundle, self
        )
        self.dataset_dialog = dialog
        dialog.open()
        self._record_activity("Opened Dataset Manager")
        return dialog

    def show_data_explorer(self, table_name: str | None = None) -> DataExplorerDialog:
        dialog = DataExplorerDialog(
            self.project_root, lambda: self.last_bundle, self
        )
        if table_name is not None:
            dialog.select_table(table_name)
        self.data_explorer_dialog = dialog
        dialog.open()
        self._record_activity(
            f"Opened Data Inspector ({table_name or 'default table'})"
        )
        return dialog

    def show_network_model_editor(self) -> DataExplorerDialog:
        dialog = self.show_data_explorer("Distribution Lines")
        dialog.setWindowTitle(
            "Network Model Editor — Read-Only Topology & Branch Parameters"
        )
        return dialog

    def show_event_log(self) -> EventLogDialog:
        dialog = EventLogDialog(lambda: self.last_bundle, self)
        self.event_log_dialog = dialog
        dialog.open()
        self._record_activity("Opened Event Log and Alert Centre history")
        return dialog

    def show_log_viewer(self) -> LogViewerDialog:
        dialog = LogViewerDialog(lambda: self.activity_log, self)
        self.log_viewer_dialog = dialog
        dialog.open()
        return dialog

    def show_api_inspector(self) -> APIInspectorDialog:
        connectivity = (
            self.last_bundle.connectivity_mode
            if self.last_bundle is not None
            else "ONLINE"
        )
        dialog = APIInspectorDialog(self.project_root, connectivity, self)
        self.api_inspector_dialog = dialog
        dialog.open()
        self._record_activity("Opened API Inspector")
        return dialog

    def show_simulation_history(self) -> SimulationHistoryDialog:
        dialog = SimulationHistoryDialog(lambda: self.last_bundle, self)
        dialog.seek_requested.connect(self.engine.seek_history_step)
        self.simulation_history_dialog = dialog
        dialog.open()
        return dialog

    def show_simulation_config(self) -> SimulationConfigDialog:
        dialog = SimulationConfigDialog(self.last_bundle, self)
        self.simulation_config_dialog = dialog
        dialog.open()
        return dialog

    def show_documentation(self, tab_title: str | None = None) -> DocumentationDialog:
        dialog = DocumentationDialog(self)
        if tab_title is not None:
            dialog.select_tab(tab_title)
        self.documentation_dialog = dialog
        dialog.open()
        return dialog

    def show_report_catalog(self) -> ReportCatalogDialog:
        dialog = ReportCatalogDialog(self)
        dialog.scope_selected.connect(self.open_report_scope)
        self.report_catalog_dialog = dialog
        dialog.open()
        return dialog

    def open_report_scope(self, scope: str) -> bool:
        self.switch_study_mode("reports")
        index = self.reports_screen.scope_combo.findData(scope)
        if index >= 0:
            self.reports_screen.scope_combo.setCurrentIndex(index)
        self._record_activity(f"Selected report scope {scope}")
        return index >= 0

    def print_report_preview(self) -> None:
        self.switch_study_mode("reports")
        self.statusBar().showMessage(
            "Print preview ready in Reports pane — use Export PDF or PNG for "
            "printer-ready output",
            8000,
        )
        self._record_activity("Opened print preview via Reports pane")

    def import_grid_model_dialog(self) -> None:
        filename, _selected = QFileDialog.getOpenFileName(
            self,
            "Import OpenDSS Grid Model (read-only preview)",
            str(self.project_root / "data" / "feeders"),
            "OpenDSS files (*.dss *.DSS);;All Files (*)",
        )
        if not filename:
            return
        dialog = self.show_dataset_manager()
        try:
            dataset = dialog.import_dataset(filename)
            self.statusBar().showMessage(
                f"Imported grid model preview {dataset.name} — {len(dataset.rows)} lines",
                6000,
            )
            self._record_activity(f"Imported grid model preview {filename}")
        except Exception as exc:
            self.statusBar().showMessage(f"GRID MODEL IMPORT FAILED: {exc}", 8000)

    def export_grid_model_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Grid Model Topology JSON",
            str(Path.home() / "gridmind_grid_model.json"),
            "JSON files (*.json)",
        )
        if not filename:
            return
        dialog = DatasetManagerDialog(self.project_root, self.last_bundle, self)
        path = dialog.export_topology_json(filename, self.last_bundle)
        self.statusBar().showMessage(f"Grid model exported → {path}", 6000)
        self._record_activity(f"Exported grid model topology → {path}")

    def import_dataset_dialog(self) -> None:
        filename, _selected = QFileDialog.getOpenFileName(
            self,
            "Import Dataset",
            str(Path.home()),
            "Datasets (*.csv *.json *.txt *.xlsx *.sqlite *.sqlite3 *.db);;All Files (*)",
        )
        if not filename:
            return
        dialog = self.show_dataset_manager()
        try:
            dialog.import_dataset(filename)
        except Exception as exc:
            self.statusBar().showMessage(f"DATASET IMPORT FAILED: {exc}", 8000)

    def open_new_window(self) -> GridMindMainWindow:
        window = GridMindMainWindow(
            project_root=self.project_root,
            sync_mode=True,
        )
        self._secondary_windows.append(window)
        window.show()
        self._record_activity("Opened a new GRIDMIND workstation window")
        return window

    def _edit_action(self, action_name: str) -> None:
        widget = QApplication.focusWidget()
        if isinstance(widget, QLineEdit):
            if action_name == "undo":
                widget.undo()
            elif action_name == "redo":
                widget.redo()
            elif action_name == "cut":
                widget.cut()
            elif action_name == "copy":
                widget.copy()
            elif action_name == "paste":
                widget.paste()
            elif action_name == "select_all":
                widget.selectAll()
            elif action_name == "delete" and widget.selectionLength() > 0:
                text = widget.text()
                start = widget.selectionStart()
                widget.setText(text[:start] + text[start + widget.selectionLength() :])
            return
        if isinstance(widget, QPlainTextEdit):
            if action_name == "undo":
                widget.undo()
            elif action_name == "redo":
                widget.redo()
            elif action_name == "cut":
                widget.cut()
            elif action_name == "copy":
                widget.copy()
            elif action_name == "paste":
                widget.paste()
            elif action_name == "select_all":
                widget.selectAll()
            elif action_name == "delete":
                cursor = widget.textCursor()
                cursor.deleteChar()
                widget.setTextCursor(cursor)
            return
        if action_name == "copy":
            current = self.study_results.tabs.currentWidget()
            if isinstance(current, QTableWidget):
                row = max(0, current.currentRow())
                self.study_results.copy_row_tsv(current, row)
            else:
                self.study_results.copy_row_tsv(self.study_results.bus_table, 0)

    def _toggle_fullscreen(self, checked: bool) -> None:
        if checked:
            self.showFullScreen()
        else:
            self.showNormal()

    def stop_playback(self) -> None:
        self.playback_timer.stop()
        self.engine.pause_playback()
        self.statusBar().showMessage(
            "Simulation stopped — state preserved for inspection", 5000
        )
        self._record_activity("Simulation stopped")

    def restart_simulation(self) -> None:
        self.playback_timer.stop()
        feeder = self._current_feeder_id()
        scenario = self._current_scenario_id()
        self.engine.reset_simulation(feeder, scenario)
        self.engine.step_simulation(1)
        self.engine.pause_playback()
        self.statusBar().showMessage(
            f"Simulation restarted — {feeder}/{scenario} at step 1", 5000
        )
        self._record_activity(f"Simulation restarted {feeder}/{scenario}")

    def accelerate_simulation(self) -> None:
        if self.speed_combo.count() <= 0:
            return
        next_index = (self.speed_combo.currentIndex() + 1) % self.speed_combo.count()
        self.speed_combo.setCurrentIndex(next_index)
        self.statusBar().showMessage(
            f"Simulation speed set to {self.speed_combo.currentText()}", 4000
        )
        self._record_activity(
            f"Simulation speed accelerated to {self.speed_combo.currentText()}"
        )

    def _on_alarms_changed(self) -> None:
        self.mark_dirty()
        self.statusBar().showMessage("Alarm acknowledgement state updated", 4000)
        self._record_activity("Alarm acknowledgement state updated")

    def _on_view_option_changed(self, name: str, enabled: bool) -> None:
        if name == "show_grid_dots":
            self._set_grid_dots(enabled)
        elif name == "show_labels":
            self._set_labels(enabled)

    def _inspect_asset_by_id(self, asset_id: str) -> bool:
        resolved = self._resolve_asset_id(asset_id)
        if resolved is None:
            return False
        if not self.sld_view.select_asset(resolved):
            return False
        self._selected_asset_id = resolved
        payload = self.sld_view.asset_payload(resolved)
        if payload is not None:
            self.study_results.set_asset_payload(payload)
        self.study_results.show_inspector()
        return True

    def _on_inspect_requested(self, asset_id: str) -> None:
        self._inspect_asset_by_id(asset_id)

    def _resolve_asset_id(self, asset_id: str) -> str | None:
        raw = asset_id.strip()
        if not raw:
            return None
        if (
            raw in self.sld_view.node_items
            or raw in self.sld_view.edge_items
            or raw in self.sld_view.switch_items
        ):
            return raw
        lower = raw.lower()
        for candidate in (raw, f"bus:{raw}", f"transformer:{raw}"):
            if candidate in self.sld_view.node_items:
                return candidate
            if candidate in self.sld_view.edge_items:
                return candidate
        for node_id, item in self.sld_view.node_items.items():
            if node_id.lower() == lower:
                return node_id
            payload = item.payload
            label = str(payload.get("label", "")).lower()
            details = payload.get("inspector_details")
            bus_id = ""
            if isinstance(details, dict):
                bus_id = str(details.get("bus_id", "")).lower()
            if label == lower or (bus_id and bus_id == lower):
                return node_id
        for edge_id, item in self.sld_view.edge_items.items():
            if edge_id.lower() == lower:
                return edge_id
            label = str(item.payload.get("label", "")).split(".")[-1].lower()
            if label == lower:
                return edge_id
        return None

    def locate_asset(self, asset_id: str) -> bool:
        """Select, center/zoom with #1565C0 halo and populate inspector."""
        resolved = self._resolve_asset_id(asset_id)
        if resolved is None:
            return False
        if not self.sld_view.focus_asset(resolved):
            return False
        self._selected_asset_id = resolved
        payload = self.sld_view.asset_payload(resolved)
        if payload is not None:
            self.study_results.set_asset_payload(payload)
        self.study_results.show_inspector()
        self.project_explorer.select_asset(resolved)
        return True

    def _inject_asset_overload(self, asset_id: str) -> None:
        self.engine.inject_scenario(
            ScenarioInjectionRequest(
                injection_type="TRANSFORMER_OVERLOAD",
                target_asset=asset_id,
                severity=1.25,
                notes=f"SLD context menu: inject overload (+25%) on {asset_id}",
            )
        )

    def _inject_bus_fault(self, bus_id: str) -> None:
        clean = bus_id.strip()
        if not clean:
            return
        self.engine.inject_scenario(
            ScenarioInjectionRequest(
                injection_type="FEEDER_FAULT",
                target_asset=clean,
                fault_type="SLG",
                severity=1.0,
                notes=f"SLD context menu: inject SLG fault at bus {clean}",
            )
        )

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
        changed = key != self.current_study_mode
        was_overview = self.current_study_mode == "overview"
        self.current_study_mode = key
        self.study_stack.setCurrentWidget(self.study_panes[key])
        if key == "overview":
            self.sld_view.setVisible(False)
            self.top_splitter.setSizes([0, 1200])
            self.top_splitter.handle(1).setEnabled(False)
        else:
            if was_overview or not self.sld_view.isVisible():
                self.sld_view.setVisible(True)
                self.top_splitter.setSizes([980, 540])
            self.top_splitter.handle(1).setEnabled(True)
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
        nav_key = {
            "overview": "overview",
            "load_flow": "digital_twin",
            "thermal": "transformer",
            "flisr": "fault",
            "microgrid": "renewable",
            "state_est": "visibility",
            "energy_loss": "energy_loss",
            "scenario_lab": "scenario_lab",
            "reports": "reports",
        }.get(key)
        if nav_key is not None:
            self.navigation_sidebar.select_destination(nav_key)
        if changed:
            self.mark_dirty()
            self._record_activity(
                f"Switched workspace to {self.STUDY_LABELS.get(key, key)}"
            )
        self._apply_window_title()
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
        if self.current_study_mode == "overview":
            suffix = "Operations Overview & Digital Twin Command Center"
        elif self.current_study_mode == "load_flow":
            suffix = "Load Flow & Thermal Analysis"
        else:
            suffix = f"{label} Study"
        self.sld_view.set_sheet_title(
            f"{feeder} Distribution Feeder — {suffix}"
        )

    def _set_grid_dots(self, checked: bool) -> None:
        changed = False
        if hasattr(self, "sld_view"):
            changed = bool(self.sld_view.options.show_grid_dots) != checked
            self.sld_view.set_overlay_option("show_grid_dots", checked)
        if self.grid_dots_button.isChecked() != checked:
            self.grid_dots_button.blockSignals(True)
            self.grid_dots_button.setChecked(checked)
            self.grid_dots_button.blockSignals(False)
        if changed:
            self.mark_dirty()

    def _set_contour(self, checked: bool) -> None:
        changed = False
        if hasattr(self, "sld_view"):
            changed = bool(self.sld_view.options.voltage_contour) != checked
            self.sld_view.set_overlay_option("voltage_contour", checked)
        if self.contour_button.isChecked() != checked:
            self.contour_button.blockSignals(True)
            self.contour_button.setChecked(checked)
            self.contour_button.blockSignals(False)
        if self.action_voltage_contour.isChecked() != checked:
            self.action_voltage_contour.blockSignals(True)
            self.action_voltage_contour.setChecked(checked)
            self.action_voltage_contour.blockSignals(False)
        if changed:
            self.mark_dirty()

    def _set_labels(self, checked: bool) -> None:
        changed = False
        if hasattr(self, "sld_view"):
            changed = bool(self.sld_view.options.show_labels) != checked
            self.sld_view.set_overlay_option("show_labels", checked)
        if self.labels_button.isChecked() != checked:
            self.labels_button.blockSignals(True)
            self.labels_button.setChecked(checked)
            self.labels_button.blockSignals(False)
        if self.action_telemetry_labels.isChecked() != checked:
            self.action_telemetry_labels.blockSignals(True)
            self.action_telemetry_labels.setChecked(checked)
            self.action_telemetry_labels.blockSignals(False)
        if changed:
            self.mark_dirty()

    def reset_layout(self) -> None:
        self.left_dock.setVisible(True)
        self.analysis_pane.setVisible(True)
        self.study_results.setVisible(True)
        self.action_toggle_palette.setChecked(True)
        self.action_toggle_analysis.setChecked(True)
        self.action_toggle_results.setChecked(True)
        self.left_dock.setMinimumWidth(205)
        self.left_dock.setMaximumWidth(235)
        self.resizeDocks([self.left_dock], [228], Qt.Orientation.Horizontal)
        if self.current_study_mode == "overview":
            self.sld_view.setVisible(False)
            self.top_splitter.setSizes([0, 1200])
            self.top_splitter.handle(1).setEnabled(False)
        else:
            self.sld_view.setVisible(True)
            self.top_splitter.setSizes([980, 540])
            self.top_splitter.handle(1).setEnabled(True)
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
        snapshot_signature = self._current_snapshot_signature()
        if (
            not self._initializing
            and not self._loading_project
            and self._snapshot_signature
            and snapshot_signature != self._snapshot_signature
        ):
            self.mark_dirty()
        self._snapshot_signature = snapshot_signature
        self._apply_window_title()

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
        self.connection_label.setText(
            f"Internal Services: {bundle.connectivity_mode} · API 127.0.0.1:8000"
        )
        alert_count = len(bundle.alerts)
        self.notification_label.setText(
            f"Notifications: {alert_count} alerts · scenario {bundle.scenario_id}"
        )
        self.notification_label.setStyleSheet(
            f"color: {'#B91C1C' if alert_count else '#2E7D32'};"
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
        self._record_activity(f"{title}: {message}")

    def _on_error(self, message: str) -> None:
        self.last_error = message
        self.statusBar().showMessage(f"ENGINE ERROR: {message}", 12000)
        self._record_activity(f"ERROR: {message}")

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
        return self._inspect_asset_by_id(asset_id)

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
            f"GRIDMIND Power System Workstation v6.2.0 — Classic ETAP Light CAD "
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
            "verified ONNX Runtime plugins, HiGHS MILP and WLS state estimation.\n"
            "• v6.2.0 Industrial UI Polish: zero-clipping engineering ribbon, "
            "external chart legend bars, Scenario Lab card/table layout, compact "
            "full-width Overview command centre and refined Qt CAD chrome.\n"
            "• v6.0.0 Engineering Suite: .gmd projects, Ctrl+F search, SLD path "
            "highlight/context injectors, AI Model Manager, calculation toolkit, "
            "diagnostics, preferences and alarm lifecycle."
        )

    def show_about_dialog(self) -> None:
        QMessageBox.about(
            self,
            "About GRIDMIND — Software-Only & Safety Boundaries",
            self.about_text(),
        )

    # ----------------------------- lifecycle ------------------------------- #
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._confirm_unsaved_changes():
            event.ignore()
            return
        self.playback_timer.stop()
        if hasattr(self, "clock_timer"):
            self.clock_timer.stop()
        for window in list(self._secondary_windows):
            if window is not self:
                window.close()
        self._secondary_windows.clear()
        if self.gateway_process is not None:
            self.gateway_process.terminate()
            if not self.gateway_process.waitForFinished(1500):
                self.gateway_process.kill()
        if self._owns_engine:
            self.engine.shutdown()
        super().closeEvent(event)
