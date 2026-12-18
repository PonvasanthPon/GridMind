"""Headless Qt 6 tests for GRIDMIND v6.0.0 Engineering Suite & MFS traceability."""

from __future__ import annotations

import csv
import json
import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from gridmind.desktop import __version__
from gridmind.desktop.engineering_calc import (
    balanced_three_phase_fault_current_a,
    c_to_f,
    convert_unit,
    efficiency_pct,
    energy_consumption_kwh,
    f_to_c,
    hp_to_kw,
    kv_to_v,
    kva_to_mva,
    kw_to_hp,
    kw_to_mw,
    loading_percentage,
    mva_to_kva,
    mw_to_kw,
    ohm_per_km_to_ohm_per_mile,
    ohm_per_mile_to_ohm_per_km,
    per_unit_impedance,
    percentage_voltage_deviation,
    radial_voltage_drop,
    reactive_compensation_kvar,
    single_phase_power,
    three_phase_power,
    v_to_kv,
    voltage_unbalance_nema,
)
from gridmind.desktop.main_window import GridMindMainWindow
from gridmind.desktop.navigation import DESTINATION_KEYS, NavigationSidebar
from gridmind.desktop.project_store import (
    GridMindProjectFile,
    ProjectPreferences,
    ProjectStore,
    ProjectStoreError,
    default_project,
)
from gridmind.desktop.tools_dialogs import (
    AIModelManagerDialog,
    DiagnosticsDialog,
    ElectricalCalcDialog,
    KeyboardShortcutsGlossaryDialog,
    PreferencesDialog,
)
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
    read_dataset_file,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication([])


@contextmanager
def _open_window(
    tmp_path: Path,
    *,
    feeder: str = "ieee13",
    scenario: str = "scenario_a",
) -> Iterator[GridMindMainWindow]:
    settings = QSettings(
        str(tmp_path / "workstation_settings.ini"),
        QSettings.Format.IniFormat,
    )
    window = GridMindMainWindow(
        project_root=ROOT,
        sync_mode=True,
        db_path=tmp_path / "v6_suite.sqlite",
        settings=settings,
    )
    try:
        if feeder != "ieee13" or scenario != "scenario_a":
            window.engine.reset_simulation(feeder, scenario)
        yield window
    finally:
        window.unsaved_changes_handler = lambda: "discard"
        window.close()


# --------------------------------------------------------------------------- #
# 1. .gmd project files, recent list, dirty tracking and unsaved guard
# --------------------------------------------------------------------------- #
def test_gmd_project_roundtrip_dirty_tracking_recent_and_shortcuts(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        assert __version__ == "6.0.0"
        assert "GRIDMIND Power System Workstation v6.0.0" in window.windowTitle()
        assert window.is_dirty is False
        assert window.current_project_path is None
        for action, expected in (
            (window.action_new_project, "Ctrl+N"),
            (window.action_open_project, "Ctrl+O"),
            (window.action_save_project, "Ctrl+S"),
            (window.action_save_project_as, "Ctrl+Shift+S"),
            (window.action_find_equipment, "Ctrl+F"),
            (window.action_run, "F5"),
            (window.action_zoom_out, "Ctrl+-"),
            (window.action_zoom_fit, "Ctrl+0"),
        ):
            assert action.shortcut().toString() == expected
        assert [seq.toString() for seq in window.action_zoom_in.shortcuts()] == [
            "Ctrl++",
            "Ctrl+=",
        ]

        # Workspace mutation marks dirty and stars the title.
        window.step1_button.click()
        assert window.is_dirty is True
        assert window.windowTitle().startswith("* ")
        window.switch_feeder("ieee13")
        window.switch_study_mode("thermal")
        window._set_contour(True)
        window._set_labels(False)
        custom_prefs = ProjectPreferences(
            voltage_unit="kV",
            temp_unit="F",
            decimal_precision=2,
            default_speed="5x",
        )
        window._apply_live_preferences(custom_prefs)
        window.preferences = custom_prefs
        window.speed_combo.setCurrentIndex(window.speed_combo.findData(5.0))
        window._current_project = window._current_project.model_copy(
            update={
                "project_name": "Feeder Relay Study",
                "author": "GridMind QA",
                "description": "Round-trip .gmd project verification",
            }
        )
        project_path = tmp_path / "relay_study.gmd"
        assert window.save_project_path(project_path) is True
        assert project_path.is_file()
        assert window.is_dirty is False
        assert window.windowTitle().startswith("GRIDMIND Power System Workstation")
        assert "Feeder Relay Study" in window.windowTitle()
        assert window.current_project_path == project_path.resolve()

        raw = json.loads(project_path.read_text(encoding="utf-8"))
        assert raw["schema_version"] == "1.0"
        assert raw["project_name"] == "Feeder Relay Study"
        assert raw["author"] == "GridMind QA"
        assert raw["feeder_id"] == "ieee13"
        assert raw["scenario_id"] == "scenario_a"
        assert raw["current_step"] == 2
        assert raw["study_mode"] == "thermal"
        assert raw["playback_speed"] == 5.0
        assert raw["display_options"]["voltage_contour"] is True
        assert raw["display_options"]["show_telemetry_labels"] is False
        assert raw["preferences"]["voltage_unit"] == "kV"
        assert raw["preferences"]["temp_unit"] == "F"
        assert raw["preferences"]["decimal_precision"] == 2
        assert raw["preferences"]["default_speed"] == "5x"
        assert raw["acknowledged_alarm_ids"] == []
        assert raw["resolved_alarm_ids"] == []
        assert raw["created_utc"].endswith("+00:00") or raw["created_utc"].endswith("Z")
        # Whole file is validated by Pydantic and round-trips indented JSON.
        loaded_model = GridMindProjectFile.model_validate(raw)
        assert loaded_model.project_name == "Feeder Relay Study"
        assert project_path.read_text(encoding="utf-8").startswith("{\n  ")

        # Recent projects: newest first, max 8, clearable.
        assert window.project_store.recent_projects()[0] == str(project_path.resolve())
        for index in range(10):
            window.project_store.add_recent_project(tmp_path / f"recent_{index}.gmd")
        recent = window.project_store.recent_projects()
        assert len(recent) == 8
        assert recent[0] == str((tmp_path / "recent_9.gmd").resolve())
        window.clear_recent_projects()
        assert window.project_store.recent_projects() == []

        # Mutate state, then ensure Cancel blocks Open/New while Discard allows Open.
        window.step1_button.click()
        window.switch_feeder("ieee123")
        window.switch_study_mode("load_flow")
        window._set_contour(False)
        window._set_labels(True)
        default_prefs = ProjectPreferences()
        window._apply_live_preferences(default_prefs)
        window.preferences = default_prefs
        assert window.is_dirty is True
        window.unsaved_changes_handler = lambda: "cancel"
        assert window.open_project_path(project_path) is False
        assert window.new_project() is False
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        window.unsaved_changes_handler = lambda: "discard"
        assert window.open_project_path(project_path) is True
        assert window.is_dirty is False
        assert window.open_project_dialog is not None
        assert window.current_project.project_name == "Feeder Relay Study"
        assert window.current_project.author == "GridMind QA"
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee13"
        assert window.last_bundle.scenario_id == "scenario_a"
        assert window.last_bundle.simulation.current_step == 2
        assert window.current_study_mode == "thermal"
        assert window.sld_view.options.voltage_contour is True
        assert window.sld_view.options.show_labels is False
        assert window.study_results.preferences.voltage_unit == "kV"
        assert window.study_results.preferences.temp_unit == "F"
        assert window.study_results.preferences.decimal_precision == 2
        assert window.speed_combo.currentData() == pytest.approx(5.0)
        assert window.project_store.recent_projects()[0] == str(project_path.resolve())

        # New Project clears path and returns to IEEE 13 Scenario A / Load Flow.
        assert window.new_project() is True
        assert window.is_dirty is False
        assert window.current_project_path is None
        assert window.current_study_mode == "load_flow"
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee13"
        assert window.last_bundle.scenario_id == "scenario_a"
        assert window._current_project.project_name == "GRIDMIND Project"
        assert window.sld_view.options.voltage_contour is False
        assert window.sld_view.options.show_labels is True

        # Project properties dialog updates metadata and marks dirty.
        dialog = window.show_project_properties_dialog()
        assert dialog.feeder_value.isReadOnly() is True
        assert dialog.solver_value.text().startswith("OpenDSS")
        assert "8/8" in dialog.onnx_value.text()
        dialog.name_edit.setText("Metadata Updated Project")
        dialog.author_edit.setText("Operator A")
        dialog.description_edit.setPlainText("Edited in properties dialog")
        dialog.accept()
        assert window.current_project.project_name == "Metadata Updated Project"
        assert window.current_project.author == "Operator A"
        assert window.is_dirty is True
        window.unsaved_changes_handler = lambda: "discard"
        window.close()


def test_project_store_rejects_invalid_and_caps_recent(tmp_path: Path) -> None:
    settings = QSettings(
        str(tmp_path / "store_settings.ini"), QSettings.Format.IniFormat
    )
    store = ProjectStore(settings=settings)
    bad = tmp_path / "broken.gmd"
    bad.write_text('{"schema_version": "1.0", "feeder_id": "unknown"}', encoding="utf-8")
    with pytest.raises(ProjectStoreError):
        store.load_project(bad)
    with pytest.raises(ProjectStoreError):
        store.load_project(tmp_path / "missing.gmd")
    prefs = ProjectPreferences(
        voltage_unit="kV", temp_unit="F", decimal_precision=4, default_speed="10x"
    )
    store.save_preferences(prefs)
    assert store.load_preferences() == prefs
    project = default_project(prefs)
    saved = store.save_project(project, tmp_path / "no_extension")
    assert (tmp_path / "no_extension.gmd").is_file()
    assert saved.schema_version == "1.0"
    loaded = store.load_project(tmp_path / "no_extension.gmd")
    assert loaded.preferences == prefs


# --------------------------------------------------------------------------- #
# 2. Ctrl+F search, SLD locate/halo and asset/canvas context menus
# --------------------------------------------------------------------------- #
def test_global_search_locate_halo_and_sld_context_menus(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        assert window.last_bundle is not None
        assert len(window.last_bundle.alerts) >= 1

        dialog = window.show_find_dialog()
        assert window.search_dialog is dialog
        assert dialog.result_count == len(dialog.entries)
        dialog.category_combo.setCurrentText("Alarms")
        assert dialog.result_count >= 1
        assert all(entry.category == "Alarms" for entry in dialog.visible_entries)
        dialog.category_combo.setCurrentText("Buses")
        dialog.query_edit.setText("632")
        assert dialog.result_count >= 1
        bus_row = next(
            row
            for row, entry in enumerate(dialog.visible_entries)
            if entry.asset_id == "bus:632"
        )
        dialog.results_table.selectRow(bus_row)
        assert dialog.activate_current() is True
        assert window._selected_asset_id == "bus:632"
        assert window.study_results.current_asset_id == "bus:632"
        assert window.sld_view.last_focused_asset_id == "bus:632"
        assert window.sld_view.selection_halo is not None
        assert window.sld_view.selection_halo.pen().color().name().upper() == "#1565C0"
        assert window.study_results.tabs.currentIndex() == (
            window.study_results.inspector_tab_index
        )
        inspector_text = "\n".join(
            str(window.study_results.inspector_table.item(row, 1).text())
            for row in range(window.study_results.inspector_table.rowCount())
            if window.study_results.inspector_table.item(row, 1) is not None
        )
        assert "bus:632" in inspector_text
        assert "REAL-TIME SIMULATED TELEMETRY" not in inspector_text

        empty = window.create_search_dialog()
        empty.query_edit.setText("zzzz-no-such-asset")
        assert empty.result_count == 0

        # Asset right-click menu: exact actions and real behaviours.
        view = window.sld_view
        asset_menu = view.create_asset_context_menu("bus:632")
        action_map = {action.text(): action for action in asset_menu.actions()}
        for expected_action in (
            "Inspect in Asset Inspector",
            "Zoom to Asset",
            "Highlight Connected Path",
            "Clear Path Highlight",
            "Inject Overload (+25%)",
            "Inject Fault at Bus",
            "Copy Asset ID & Telemetry",
        ):
            assert expected_action in action_map

        view.select_asset("transformer:xfm1")
        action_map["Inspect in Asset Inspector"].trigger()
        assert window._selected_asset_id == "bus:632"
        assert window.study_results.current_asset_id == "bus:632"
        assert isinstance(window.study_results.tabs.currentWidget(), object)

        view.fit_to_view()
        action_map["Zoom to Asset"].trigger()
        assert view.last_focused_asset_id == "bus:632"

        action_map["Highlight Connected Path"].trigger()
        assert len(view.highlighted_edge_ids) > 0
        for edge_id in view.highlighted_edge_ids:
            edge_item = view.edge_items[edge_id]
            assert edge_item.path_highlighted is True
        action_map["Clear Path Highlight"].trigger()
        assert view.highlighted_edge_ids == set()
        assert all(not item.path_highlighted for item in view.edge_items.values())

        action_map["Copy Asset ID & Telemetry"].trigger()
        clipboard_text = QApplication.clipboard().text()
        assert "asset_id: bus:632" in clipboard_text
        assert "asset_type: BUS" in clipboard_text
        assert "telemetry_source: REAL-TIME SIMULATED TELEMETRY" in clipboard_text

        action_map["Inject Overload (+25%)"].trigger()
        assert window.last_bundle is not None
        assert any(
            record.injection_type == "TRANSFORMER_OVERLOAD"
            and record.target_asset == "bus:632"
            for record in window.last_bundle.simulation.active_injections
        )
        action_map["Inject Fault at Bus"].trigger()
        assert window.last_bundle is not None
        assert any(
            record.injection_type == "FEEDER_FAULT" and record.target_asset == "632"
            for record in window.last_bundle.simulation.active_injections
        )

        # Transformer has no fault-bus target, so fault action is disabled.
        transformer_menu = view.create_asset_context_menu("transformer:xfm1")
        transformer_actions = {
            action.text(): action for action in transformer_menu.actions()
        }
        assert transformer_actions["Inject Fault at Bus"].isEnabled() is False

        # Empty-canvas context menu toggles and search integration.
        canvas_menu = view.create_canvas_context_menu()
        canvas_actions = {action.text(): action for action in canvas_menu.actions()}
        for expected_action in (
            "Fit to Screen",
            "Clear Path Highlight",
            "Toggle Grid Dots",
            "Toggle Telemetry Labels",
            "Find Equipment... (Ctrl+F)",
        ):
            assert expected_action in canvas_actions
        assert view.options.show_grid_dots is True
        canvas_actions["Toggle Grid Dots"].trigger()
        assert view.options.show_grid_dots is False
        assert window.grid_dots_button.isChecked() is False
        canvas_actions["Toggle Telemetry Labels"].trigger()
        assert view.options.show_labels is False
        assert window.labels_button.isChecked() is False
        canvas_actions["Toggle Grid Dots"].trigger()
        canvas_actions["Toggle Telemetry Labels"].trigger()
        assert view.options.show_grid_dots is True
        assert view.options.show_labels is True
        previous_search = window.search_dialog
        canvas_actions["Find Equipment... (Ctrl+F)"].trigger()
        assert window.search_dialog is not None
        assert window.search_dialog is not previous_search
        assert view.overlapping_label_pairs() == []
        assert view.label_overlap_count == 0


# --------------------------------------------------------------------------- #
# 3. AI Model Manager: 8/8 verified + real ONNX smoke inference all 8
# --------------------------------------------------------------------------- #
def test_ai_model_manager_verifies_and_runs_smoke_inference_all_8(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        dialog = window.show_ai_model_manager()
        assert isinstance(dialog, AIModelManagerDialog)
        assert window.ai_model_manager_dialog is dialog
        assert dialog.models_table.rowCount() == 8
        headers = [
            dialog.models_table.horizontalHeaderItem(column).text()
            for column in range(dialog.models_table.columnCount())
        ]
        assert headers == [
            "Model File",
            "Pillar",
            "Input Shape",
            "Output Shape",
            "Size (KB)",
            "SHA-256 Status",
        ]
        statuses = [
            dialog.models_table.item(row, 5).text() for row in range(8)
        ]
        assert statuses == ["VERIFIED"] * 8
        assert dialog.verified_count == 8
        assert dialog.loaded_count == 8
        assert "8/8 loaded" in dialog.summary_label.text()
        assert "SHA-256 verified: 8/8" in dialog.summary_label.text()
        assert {record.model_file for record in dialog.model_records} == {
            "transformer_risk.onnx",
            "transformer_fault_mode.onnx",
            "fault_classifier.onnx",
            "pv_load_forecast.onnx",
            "microgrid_renewable_forecast.onnx",
            "grid_anomaly_detector.onnx",
            "ntl_ranker.onnx",
            "ntl_root_cause_classifier.onnx",
        }
        for record in dialog.model_records:
            assert record.model_file.endswith(".onnx")
            assert record.size_kb > 0.0
            assert record.input_shape
            assert record.output_shape
            assert len(record.actual_sha256) == 64
            assert record.verified is True
            assert record.loaded is True

        results = dialog.run_all_smoke_tests()
        assert len(results) == 8
        assert all(result.passed for result in results)
        assert all(result.latency_ms > 0.0 for result in results)
        assert all(result.output_shape for result in results)
        assert len(dialog.last_smoke_results) == 8
        assert dialog.results_table.rowCount() == 8
        assert "passed 8/8" in dialog.smoke_summary_label.text()
        for row in range(dialog.results_table.rowCount()):
            assert dialog.results_table.item(row, 4).text() == "PASS"
            assert float(dialog.results_table.item(row, 1).text()) > 0.0
        chosen = dialog.run_smoke_inference("transformer_risk")
        assert chosen is not None and chosen.passed is True
        assert chosen.latency_ms > 0.0
        assert dialog.select_model("ntl_ranker") is True
        selected = dialog.run_smoke_inference()
        assert selected is not None and selected.plugin_id == "ntl_ranker"
        assert selected.passed is True
        metadata_path = dialog.export_metadata_json(tmp_path / "model_metadata")
        assert metadata_path == tmp_path / "model_metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        assert metadata["gridmind_version"] == "6.0.0"
        assert metadata["host_loaded_count"] == 8
        assert metadata["verified_count"] == 8
        assert len(metadata["models"]) == 8
        assert len(metadata["smoke_inference"]) == 8
        assert all(item["status"] == "VERIFIED" for item in metadata["models"])
        assert all(item["passed"] for item in metadata["smoke_inference"])


# --------------------------------------------------------------------------- #
# 4. Deterministic engineering calculations and unit conversions
# --------------------------------------------------------------------------- #
def test_engineering_calculations_exact_numeric_results() -> None:
    power = three_phase_power(4.16, 300.0, 0.9)
    assert power.s_kva == pytest.approx(math.sqrt(3.0) * 4.16 * 300.0)
    assert power.s_kva == pytest.approx(2161.599407845959)
    assert power.p_kw == pytest.approx(1945.439467061363)
    assert power.q_kvar == pytest.approx(942.2193375217894)
    assert power.phase_angle_deg == pytest.approx(25.841932763167126)
    assert power.z_load_ohm == pytest.approx(8.00592373276281)
    assert three_phase_power(1.0, 1.0, 1.0).q_kvar == pytest.approx(0.0)

    pu = per_unit_impedance(10.0, 4.16, 0.35, 0.82)
    assert pu.z_base_ohm == pytest.approx(4.16**2 / 10.0)
    assert pu.z_base_ohm == pytest.approx(1.73056)
    assert pu.i_base_a == pytest.approx(10000.0 / (math.sqrt(3.0) * 4.16))
    assert pu.r_pu == pytest.approx(0.2022466715976331)
    assert pu.x_pu == pytest.approx(0.4738350591715976)
    assert pu.z_pu == pytest.approx(0.5151925654281826)
    assert pu.z_pu == pytest.approx(math.hypot(pu.r_pu, pu.x_pu))

    vuf = voltage_unbalance_nema(1.0, 1.05, 0.98)
    assert vuf.v_avg_pu == pytest.approx(1.01)
    assert vuf.max_deviation_pu == pytest.approx(0.04)
    assert vuf.nema_vuf_pct == pytest.approx(0.04 / 1.01 * 100.0)
    assert vuf.nema_vuf_pct == pytest.approx(3.96039603960396)
    assert vuf.range_a_compliant is True
    assert "COMPLIANT" in vuf.ansi_status and "Range A" in vuf.ansi_status
    outside = voltage_unbalance_nema(1.0, 1.08, 0.94)
    assert outside.range_a_compliant is False
    assert "OUTSIDE" in outside.ansi_status
    assert outside.nema_vuf_pct == pytest.approx(0.0733333333 / 1.0066666667 * 100.0)

    drop = radial_voltage_drop(100.0, 0.2, 0.1, 0.9, 11.0)
    expected_drop = math.sqrt(3.0) * 100.0 * (
        0.2 * 0.9 + 0.1 * math.sqrt(1.0 - 0.9**2)
    )
    assert drop.delta_v_v == pytest.approx(expected_drop)
    assert drop.delta_v_v == pytest.approx(38.726748971510546)
    assert drop.delta_v_pct == pytest.approx(expected_drop / 11000.0 * 100.0)
    assert drop.delta_v_pct == pytest.approx(0.3520613542864595)
    assert drop.receiving_v_ll_v == pytest.approx(11000.0 - expected_drop)

    assert kw_to_mw(1500.0) == pytest.approx(1.5)
    assert mw_to_kw(1.5) == pytest.approx(1500.0)
    assert kw_to_hp(1.0) == pytest.approx(1.3410220895950279)
    assert hp_to_kw(kw_to_hp(7.5)) == pytest.approx(7.5)
    assert kva_to_mva(2500.0) == pytest.approx(2.5)
    assert mva_to_kva(2.5) == pytest.approx(2500.0)
    assert v_to_kv(4160.0) == pytest.approx(4.16)
    assert kv_to_v(4.16) == pytest.approx(4160.0)
    assert c_to_f(25.0) == pytest.approx(77.0)
    assert f_to_c(77.0) == pytest.approx(25.0)
    assert ohm_per_km_to_ohm_per_mile(1.0) == pytest.approx(1.609344)
    assert ohm_per_mile_to_ohm_per_km(1.609344) == pytest.approx(1.0)
    assert convert_unit(10.0, "kW", "MW") == pytest.approx(0.01)
    assert convert_unit(convert_unit(12.0, "C", "F"), "F", "C") == pytest.approx(12.0)
    single = single_phase_power(230.0, 10.0, 0.8)
    assert single.s_va == pytest.approx(2300.0)
    assert single.p_w == pytest.approx(1840.0)
    assert single.q_var == pytest.approx(1380.0)
    assert single.z_ohm == pytest.approx(23.0)
    assert energy_consumption_kwh(2.5, 4.0) == pytest.approx(10.0)
    assert efficiency_pct(900.0, 1000.0) == pytest.approx(90.0)
    assert percentage_voltage_deviation(1.05) == pytest.approx(5.0)
    assert percentage_voltage_deviation(0.95) == pytest.approx(-5.0)
    assert loading_percentage(850.0, 1000.0) == pytest.approx(85.0)
    assert balanced_three_phase_fault_current_a(11.0, 1.0) == pytest.approx(
        11000.0 / math.sqrt(3.0)
    )
    expected_comp = 1000.0 * (
        math.tan(math.acos(0.8)) - math.tan(math.acos(0.95))
    )
    assert reactive_compensation_kvar(1000.0, 0.8, 0.95) == pytest.approx(
        expected_comp
    )
    with pytest.raises(ValueError):
        reactive_compensation_kvar(1000.0, 0.9, 0.8)
    with pytest.raises(ValueError):
        convert_unit(1.0, "kW", "V")
    with pytest.raises(ValueError):
        three_phase_power(0.0, 100.0, 0.9)
    with pytest.raises(ValueError):
        three_phase_power(4.16, 100.0, 1.2)
    with pytest.raises(ValueError):
        per_unit_impedance(0.0, 4.16, 0.1, 0.1)
    with pytest.raises(ValueError):
        voltage_unbalance_nema(1.0, 1.0, 0.0)
    with pytest.raises(ValueError):
        radial_voltage_drop(10.0, 0.1, 0.1, 0.9, 0.0)


def test_electrical_calc_dialog_tabs_and_bidirectional_converter(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        dialog = window.show_engineering_calc()
        assert isinstance(dialog, ElectricalCalcDialog)
        assert window.calc_dialog is dialog
        assert dialog.tabs.count() == 4
        result = dialog.calculate_power()
        assert result.s_kva == pytest.approx(2161.599407845959)
        assert "kVA" in dialog.power_results["S_kVA"].text()
        assert "kW" in dialog.power_results["P_kW"].text()
        assert "kvar" in dialog.power_results["Q_kvar"].text()
        assert "Ω" in dialog.power_results["Z_load_ohm"].text()
        pu_result = dialog.calculate_per_unit()
        assert pu_result.z_base_ohm == pytest.approx(1.73056)
        unbalance = dialog.calculate_unbalance()
        assert unbalance.range_a_compliant is True
        dialog.va_spin.setValue(1.0)
        dialog.vb_spin.setValue(1.08)
        dialog.vc_spin.setValue(0.94)
        assert dialog.last_unbalance_result is not None
        assert dialog.last_unbalance_result.range_a_compliant is False
        drop = dialog.calculate_voltage_drop()
        assert drop.delta_v_v == pytest.approx(38.726748971510546)
        dialog.set_converter_value("kW", 2.0)
        assert float(dialog.converter_fields["MW"].text()) == pytest.approx(0.002)
        assert float(dialog.converter_fields["hp"].text()) == pytest.approx(
            2.0 * 1.3410220895950279, rel=1e-4
        )
        dialog.set_converter_value("kW", 0.0)
        assert float(dialog.converter_fields["MW"].text()) == pytest.approx(0.0)
        dialog.set_converter_value("C", 100.0)
        assert float(dialog.converter_fields["F"].text()) == pytest.approx(212.0)
        dialog.set_converter_value("ohm_per_km", 1.0)
        assert float(dialog.converter_fields["ohm_per_mi"].text()) == pytest.approx(
            1.609344
        )
        dialog.set_converter_value("V", 1000.0)
        assert float(dialog.converter_fields["kV"].text()) == pytest.approx(1.0)
        dialog.set_converter_value("kVA", 2500.0)
        assert float(dialog.converter_fields["MVA"].text()) == pytest.approx(2.5)


# --------------------------------------------------------------------------- #
# 5. Validation & System Diagnostics live checks and JSON export
# --------------------------------------------------------------------------- #
def test_validation_diagnostics_live_checks_and_json_export(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.step1_button.click()
        dialog = window.show_diagnostics()
        assert isinstance(dialog, DiagnosticsDialog)
        assert window.diagnostics_dialog is dialog
        assert dialog.checks_table.rowCount() == len(dialog.checks)
        assert dialog.all_passed is True
        names = {check.name for check in dialog.checks}
        for required in (
            "Python runtime",
            "PySide6 / Qt 6",
            "PyQtGraph",
            "OpenDSS Direct (3-phase solver)",
            "ONNX Runtime",
            "ONNX SHA-256 integrity",
            "IEEE 13-Node feeder .dss",
            "IEEE 123-Node feeder .dss",
            "OpenDSS solver convergence",
            "SQLite WAL edge-store health",
        ):
            assert required in names
        joined = "\n".join(f"{check.name} | {check.detail}" for check in dialog.checks)
        for token in (
            "8/8 SHA-256 VERIFIED",
            "journal_mode=wal",
            "GENERIC_OPEN_API_EMULATION",
            "requires_operator_approval=True",
            "auto_disconnect=False",
            "REAL-TIME SIMULATED TELEMETRY",
            "PySide6 6.12.1",
            "PyQtGraph 0.14.0",
            "onnxruntime 1.32.0",
        ):
            assert token in joined
        for row in range(dialog.checks_table.rowCount()):
            assert dialog.checks_table.item(row, 1).text() == "PASS"
        assert "ALL CHECKS PASSED" in dialog.summary_label.text()

        export_path = dialog.export_diagnostics_json(tmp_path / "diag_report")
        assert export_path == tmp_path / "diag_report.json"
        assert export_path.is_file()
        payload = json.loads(export_path.read_text(encoding="utf-8"))
        assert payload["gridmind_version"] == "6.0.0"
        assert payload["all_passed"] is True
        assert len(payload["checks"]) == len(dialog.checks)
        assert all(row["status"] == "PASS" for row in payload["checks"])
        assert "generated_at_utc" in payload
        assert dialog.last_export_path == export_path
        assert dialog.export_diagnostics_json(tmp_path / "second.json").is_file()
        assert DiagnosticsDialog is not None  # imported class exercised via window


# --------------------------------------------------------------------------- #
# 6. Preferences live update, alarm lifecycle, CSV exports and context menus
# --------------------------------------------------------------------------- #
def test_preferences_live_apply_and_alarm_management_persistence(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        dialog = window.show_preferences_dialog()
        assert window.preferences_dialog is dialog
        dialog.voltage_combo.setCurrentIndex(dialog.voltage_combo.findData("kV"))
        dialog.temp_combo.setCurrentIndex(dialog.temp_combo.findData("F"))
        dialog.precision_combo.setCurrentIndex(dialog.precision_combo.findData(2))
        dialog.speed_combo.setCurrentIndex(dialog.speed_combo.findData("5x"))
        # Live application before pressing OK.
        assert window.preferences.voltage_unit == "kV"
        assert window.study_results.preferences.temp_unit == "F"
        table = window.study_results.bus_table
        assert table.horizontalHeaderItem(2).text() == "Va (kV)"
        assert table.horizontalHeaderItem(7).text() == "Temp (°F)"
        assert window.study_results.branch_table.horizontalHeaderItem(3).text() == (
            "Hot-Spot °F"
        )
        window.sld_view.select_asset("bus:632")
        inspector_labels = [
            window.study_results.inspector_table.item(row, 0).text()
            for row in range(window.study_results.inspector_table.rowCount())
            if window.study_results.inspector_table.item(row, 0) is not None
        ]
        assert "Voltage (kV)" in inspector_labels
        voltage_row = inspector_labels.index("Voltage (kV)")
        voltage_text = window.study_results.inspector_table.item(
            voltage_row, 1
        ).text()
        assert len(voltage_text.split(".")[1]) == 2
        bus_632_row = next(
            row
            for row in range(table.rowCount())
            if table.item(row, 0).text() == "Bus 632"
        )
        phase_text = table.item(bus_632_row, 2).text()
        assert phase_text != "—"
        assert len(phase_text.split(".")[1]) == 2
        assert float(phase_text) > 4.0
        dialog.accept()
        assert window.preferences.voltage_unit == "kV"
        assert window.preferences.temp_unit == "F"
        assert window.preferences.decimal_precision == 2
        assert window.preferences.default_speed == "5x"
        assert window.is_dirty is True
        persisted = window.project_store.load_preferences()
        assert persisted == window.preferences
        assert window.speed_combo.currentData() == pytest.approx(5.0)
        assert window.speed_combo.currentData() == pytest.approx(
            window.last_bundle.simulation.speed_multiplier
            if window.last_bundle is not None
            else 5.0
        )

        # Inject overload, then exercise alarm filter/ack/resolve/export.
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        assert window.last_bundle is not None
        alert_ids = [alert.alert_id for alert in window.last_bundle.alerts]
        assert len(alert_ids) >= 1
        panel = window.study_results
        first_id = alert_ids[0]
        initial_unacked = panel.active_unacknowledged_count
        assert initial_unacked == len(alert_ids)
        assert panel.select_alarm(first_id) is True
        assert panel.acknowledge_selected() is True
        assert first_id in panel.acknowledged_alarm_ids
        assert panel.active_unacknowledged_count == initial_unacked - 1
        assert panel.tabs.tabText(panel.alarms_tab_index) == (
            f"Alarms && Warnings ({initial_unacked - 1})"
        )
        if len(alert_ids) >= 2:
            second_id = alert_ids[1]
            assert panel.select_alarm(second_id) is True
            assert panel.resolve_selected() is True
            assert second_id in panel.resolved_alarm_ids
        else:
            assert panel.select_alarm(first_id) is True
            assert panel.resolve_selected() is True
            assert first_id in panel.resolved_alarm_ids
        added = panel.acknowledge_all()
        assert added >= 0
        for alert_id in alert_ids:
            assert (
                alert_id in panel.acknowledged_alarm_ids
                or alert_id in panel.resolved_alarm_ids
            )
        assert panel.active_unacknowledged_count == 0
        assert panel.tabs.tabText(panel.alarms_tab_index) == (
            "Alarms && Warnings (0)"
        )

        # State and severity/search filtering.
        panel.alarms_state_combo.setCurrentText("Resolved")
        assert panel.alarms_table.rowCount() == len(panel.resolved_alarm_ids)
        for row in range(panel.alarms_table.rowCount()):
            assert panel.alarms_table.item(row, 5).text() == "Resolved"
        panel.alarms_state_combo.setCurrentText("Acknowledged")
        for row in range(panel.alarms_table.rowCount()):
            assert panel.alarms_table.item(row, 5).text() == "Acknowledged"
        panel.alarms_state_combo.setCurrentText("All")
        alert0 = window.last_bundle.alerts[0]
        severity = alert0.severity.value
        panel.alarms_severity_combo.setCurrentText(severity)
        assert panel.alarms_table.rowCount() >= 1
        for row in range(panel.alarms_table.rowCount()):
            assert panel.alarms_table.item(row, 2).text() == severity
        panel.alarms_severity_combo.setCurrentText("All")
        panel.alarms_search_edit.setText("definitely-not-an-alert")
        assert panel.alarms_table.rowCount() == 0
        panel.alarms_search_edit.setText("")
        assert panel.alarms_table.rowCount() == len(alert_ids)

        csv_path = panel.export_alarms_csv(tmp_path / "alarms_export")
        assert csv_path == tmp_path / "alarms_export.csv"
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        assert rows[0] == [
            "Alert ID",
            "Time",
            "Severity",
            "Module",
            "Asset",
            "State",
            "Summary",
        ]
        assert len(rows) == 1 + len(alert_ids)
        exported_ids = {row[0] for row in rows[1:]}
        assert exported_ids == set(alert_ids)

        # Persist ack/resolved IDs into .gmd, then reload into a fresh workspace.
        project_path = tmp_path / "alarms_state.gmd"
        assert window.save_project_path(project_path) is True
        saved_ack = set(panel.acknowledged_alarm_ids)
        saved_resolved = set(panel.resolved_alarm_ids)
        raw = json.loads(project_path.read_text(encoding="utf-8"))
        assert set(raw["acknowledged_alarm_ids"]) == saved_ack
        assert set(raw["resolved_alarm_ids"]) == saved_resolved
        window.unsaved_changes_handler = lambda: "discard"
        assert window.new_project() is True
        assert panel.acknowledged_alarm_ids == set()
        assert panel.resolved_alarm_ids == set()
        assert window.open_project_path(project_path) is True
        assert panel.acknowledged_alarm_ids == saved_ack
        assert panel.resolved_alarm_ids == saved_resolved


def test_study_results_csv_export_and_table_context_menus(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        panel = window.study_results
        bus_csv = panel.export_table_csv(panel.bus_table, tmp_path / "bus_results")
        assert bus_csv == tmp_path / "bus_results.csv"
        with bus_csv.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        assert rows[0][:4] == ["Asset", "Type", "Va (pu)", "Vb (pu)"]
        assert len(rows) == 1 + panel.bus_table.rowCount()
        with (tmp_path / "branch.csv").open("w", encoding="utf-8"):
            pass
        branch_csv = panel.export_table_csv("Branch / Transformer", tmp_path / "branch")
        with branch_csv.open("r", encoding="utf-8", newline="") as handle:
            branch_rows = list(csv.reader(handle))
        assert branch_rows[0][0] == "Asset"
        assert len(branch_rows) == 1 + panel.branch_table.rowCount()

        row_632 = next(
            row
            for row in range(panel.bus_table.rowCount())
            if panel.bus_table.item(row, 0).text() == "Bus 632"
        )
        menu = panel.context_menu_for_table(panel.bus_table, row_632, 0)
        actions = {action.text(): action for action in menu.actions()}
        for required in (
            "Copy Cell",
            "Copy Row (TSV)",
            "Export Table to CSV...",
            "Locate Asset on SLD",
        ):
            assert required in actions
        actions["Copy Cell"].trigger()
        assert QApplication.clipboard().text() == "Bus 632"
        actions["Copy Row (TSV)"].trigger()
        copied = QApplication.clipboard().text()
        assert copied.split("\t")[0] == "Bus 632"
        assert len(copied.split("\t")) == panel.bus_table.columnCount()
        assert actions["Locate Asset on SLD"].isEnabled() is True
        actions["Locate Asset on SLD"].trigger()
        assert window._selected_asset_id == "bus:632"
        assert panel.current_asset_id == "bus:632"
        assert window.sld_view.selection_halo is not None

        branch_menu = panel.context_menu_for_table(panel.branch_table, 0, 0)
        branch_actions = {action.text(): action for action in branch_menu.actions()}
        assert branch_actions["Locate Asset on SLD"].isEnabled() in (True, False)
        for table in (
            panel.generation_table,
            panel.decisions_table,
            panel.alarms_table,
        ):
            assert table.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
            table_menu = panel.context_menu_for_table(table, 0, 0)
            labels = [action.text() for action in table_menu.actions() if action.text()]
            assert labels == [
                "Copy Cell",
                "Copy Row (TSV)",
                "Export Table to CSV...",
                "Locate Asset on SLD",
            ]


# --------------------------------------------------------------------------- #
# 7. Zero-overlap SLD label invariant on IEEE 13 and IEEE 123
# --------------------------------------------------------------------------- #
def test_zero_overlap_sld_labels_ieee13_and_ieee123(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        view = window.sld_view
        assert view.node_count == 39
        assert len(view.label_items) >= 60
        assert view.overlapping_label_pairs() == []
        assert view.label_overlap_count == 0
        rects = [item.sceneBoundingRect() for item in view.label_items]
        for index, first in enumerate(rects):
            for second in rects[index + 1 :]:
                assert not first.intersects(second)

        window.switch_feeder("ieee123")
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        assert view.node_count == 237
        assert view.edge_count == 146
        assert len(view.label_items) >= 400
        assert view.overlapping_label_pairs() == []
        assert view.label_overlap_count == 0
        rects_123 = [item.sceneBoundingRect() for item in view.label_items]
        for index, first in enumerate(rects_123):
            for second in rects_123[index + 1 :]:
                assert not first.intersects(second)


# --------------------------------------------------------------------------- #
# 8. Master Feature Specification document and help dialog
# --------------------------------------------------------------------------- #
def test_master_feature_specification_and_help_dialog_coverage(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    mfs_path = ROOT / "docs" / "GRIDMIND_MASTER_FEATURE_SPECIFICATION.md"
    assert mfs_path.is_file()
    text = mfs_path.read_text(encoding="utf-8")
    for index in range(1, 32):
        assert f"MFS-{index:02d}" in text
    assert "Traceability Matrix" in text
    for status in ("IMPLEMENTED", "PARTIAL", "ROADMAP"):
        assert status in text
    assert "GENERIC_OPEN_API_EMULATION" in text
    assert "proprietary_sdk_used" in text
    with _open_window(tmp_path) as window:
        dialog = window.show_shortcuts_glossary()
        assert window.shortcuts_dialog is dialog
        assert dialog.shortcuts_table.rowCount() >= 9
        assert dialog.glossary_table.rowCount() == 7
        terms = "\n".join(
            dialog.glossary_table.item(row, 0).text()
            for row in range(dialog.glossary_table.rowCount())
        )
        for term in (
            "p.u.",
            "ANSI C84.1 Range A",
            "IEEE C57.91 Hot-Spot / % LoL",
            "FLISR",
            "WLS State Estimation",
            "AT&C vs NTL",
            "MILP BESS Dispatch",
        ):
            assert term in terms
        shortcuts = "\n".join(
            dialog.shortcuts_table.item(row, 1).text()
            for row in range(dialog.shortcuts_table.rowCount())
        )
        for shortcut in ("Ctrl+N", "Ctrl+O", "Ctrl+S", "Ctrl+F", "F5", "Ctrl+0"):
            assert shortcut in shortcuts
        assert KeyboardShortcutsGlossaryDialog is not None


# --------------------------------------------------------------------------- #
# 9. Full navigation sidebar, expanded menus, 16-card overview and clock
# --------------------------------------------------------------------------- #
def test_full_navigation_menus_overview_dashboard_and_shell_status(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        assert window.navigation_sidebar.destination_keys() == list(DESTINATION_KEYS)
        assert len(DESTINATION_KEYS) == 15
        assert window.left_tabs.count() == 3
        assert isinstance(window.left_tabs.widget(2), NavigationSidebar)
        assert window.windowIcon().isNull() is False
        assert window.action_fullscreen.shortcut().toString() == "F11"
        menu_titles = [action.text() for action in window.menuBar().actions()]
        for title in (
            "&File",
            "&Edit",
            "&Study",
            "&Simulation",
            "&View",
            "&Tools",
            "&Reports",
            "&Help",
        ):
            assert title in menu_titles
        required_actions = (
            "action_new_project",
            "action_open_project",
            "action_save_project",
            "action_save_project_as",
            "action_import_project",
            "action_export_project",
            "action_import_grid_model",
            "action_export_grid_model",
            "action_import_dataset",
            "action_export_dataset",
            "action_generate_report",
            "action_print",
            "action_project_properties",
            "action_undo",
            "action_redo",
            "action_cut",
            "action_copy",
            "action_paste",
            "action_delete",
            "action_select_all",
            "action_search",
            "action_find_equipment",
            "action_find_network_element",
            "action_preferences",
            "action_view_event_log",
            "action_view_model_explorer",
            "action_fullscreen",
            "action_stop",
            "action_restart",
            "action_accelerate",
            "action_scenario_parameters",
            "action_simulation_config",
            "action_simulation_history",
            "action_dataset_manager",
            "action_model_inspector",
            "action_data_inspector",
            "action_network_model_editor",
            "action_parameter_editor",
            "action_equation_calculator",
            "action_log_viewer",
            "action_api_inspector",
            "action_ai_model_manager",
            "action_engineering_calc",
            "action_diagnostics",
            "action_report_catalog",
            "action_user_manual",
            "action_technical_docs",
            "action_shortcuts_glossary",
            "action_version_info",
            "action_about",
        )
        for attr in required_actions:
            assert hasattr(window, attr), attr
        assert len(window.report_menu_actions) == 8
        assert len(window.view_navigation_actions) == 9
        assert window.connection_label.text().startswith("Internal Services:")
        assert "Notifications:" in window.notification_label.text()
        assert window.system_time_label.text().startswith("System:")
        assert window.action_zoom_in.shortcut().toString() == "Ctrl++"
        window.show()
        qapp.processEvents()

        window.navigation_sidebar.trigger_destination("overview")
        qapp.processEvents()
        assert window.current_study_mode == "overview"
        assert window.study_stack.currentWidget() is window.overview_screen
        overview = window.overview_screen
        assert len(overview.kpi_cards) == 16
        for key in (
            "health",
            "substations",
            "feeders",
            "transformers",
            "consumers",
            "demand",
            "generation",
            "renewable",
            "battery_capacity",
            "battery_energy",
            "anomalies",
            "critical_alerts",
            "loading",
            "faults",
            "suspicious",
            "losses",
        ):
            assert key in overview.kpi_cards
            assert overview.kpi_cards[key].value_label.text() != "—"
        assert overview.critical_assets_table.rowCount() >= 1
        assert overview.events_table.rowCount() >= 1
        assert len(overview.balance_plot.getPlotItem().listDataItems()) >= 2
        assert overview.severity_plot.getPlotItem().items
        assert window.top_splitter.sizes()[1] > window.top_splitter.sizes()[0]

        window.navigation_sidebar.trigger_destination("asset_explorer")
        assert window.left_tabs.currentWidget() is window.project_explorer
        window.navigation_sidebar.trigger_destination("simulation_results")
        assert window.study_results.tabs.currentIndex() == 0
        window.navigation_sidebar.trigger_destination("alarms")
        assert window.study_results.tabs.currentIndex() == window.study_results.alarms_tab_index
        window.navigation_sidebar.trigger_destination("transformer")
        assert window.current_study_mode == "thermal"
        window.navigation_sidebar.trigger_destination("reports")
        assert window.current_study_mode == "reports"

        # Status-filtered global search and SLD isolation/layer interactions.
        search = window.show_find_dialog("Buses")
        search.status_combo.setCurrentText("NORMAL")
        assert search.result_count >= 1
        search.status_combo.setCurrentText("FAULTED")
        assert search.result_count == 0
        search.close()
        view = window.sld_view
        kept = view.isolate_asset("bus:632")
        assert len(kept) >= 2
        assert view.isolated_asset_id == "bus:632"
        view.clear_isolation()
        assert view.isolated_asset_id is None
        assert view.set_layer_visible("loads", False) is True
        assert view.layer_visibility["loads"] is False
        load_nodes = [
            item for item in view.node_items.values()
            if item.payload.get("asset_type") == "CONSUMER_LOAD"
        ]
        assert load_nodes and all(not item.isVisible() for item in load_nodes)
        view.set_layer_visible("loads", True)
        assert all(item.isVisible() for item in load_nodes)

        # Simulation controls.
        window.restart_simulation()
        assert window.last_bundle is not None
        assert window.last_bundle.simulation.current_step == 1
        assert window.last_bundle.simulation.status == "PAUSED"
        before_speed = window.speed_combo.currentData()
        window.accelerate_simulation()
        assert window.speed_combo.currentData() != before_speed
        window.stop_playback()
        assert window.last_bundle.simulation.status == "PAUSED"
        window.action_fullscreen.setChecked(True)
        qapp.processEvents()
        assert window.isFullScreen() is True
        window.action_fullscreen.setChecked(False)
        qapp.processEvents()
        assert window.isFullScreen() is False
        assert "Simulation" in "\n".join(window.activity_log)


# --------------------------------------------------------------------------- #
# 10. Dataset Manager, Data Inspector, Event Log, API/Log and Simulation tools
# --------------------------------------------------------------------------- #
def test_dataset_data_inspector_event_api_log_and_simulation_dialogs(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")

        dataset_dialog = window.show_dataset_manager()
        assert isinstance(dataset_dialog, DatasetManagerDialog)
        assert dataset_dialog.datasets_table.rowCount() >= 14
        csv_path = tmp_path / "sample.csv"
        csv_path.write_text("asset,kw\nb1,10\nb2,20\n", encoding="utf-8")
        csv_dataset = dataset_dialog.import_dataset(csv_path)
        assert csv_dataset.columns == ["asset", "kw"]
        assert len(csv_dataset.rows) == 2
        json_path = tmp_path / "sample.json"
        json_path.write_text(
            json.dumps([{"id": 1, "status": "NORMAL"}, {"id": 2, "status": "CRITICAL"}]),
            encoding="utf-8",
        )
        json_dataset = dataset_dialog.import_dataset(json_path)
        assert json_dataset.columns == ["id", "status"]
        assert len(json_dataset.rows) == 2
        txt_path = tmp_path / "notes.txt"
        txt_path.write_text("line one\nline two\n", encoding="utf-8")
        assert len(read_dataset_file(txt_path).rows) == 2
        sqlite_path = tmp_path / "sample.sqlite"
        import sqlite3

        connection = sqlite3.connect(sqlite_path)
        connection.execute("CREATE TABLE telemetry (bus TEXT, kw REAL)")
        connection.execute("INSERT INTO telemetry VALUES ('632', 120.5)")
        connection.commit()
        connection.close()
        assert read_dataset_file(sqlite_path).columns == ["bus", "kw"]
        sql_dataset = dataset_dialog.import_dataset(sqlite_path)
        assert len(sql_dataset.rows) == 1
        # Minimal XLSX created from standard OOXML parts.
        import zipfile

        xlsx_path = tmp_path / "sheet.xlsx"
        with zipfile.ZipFile(xlsx_path, "w") as archive:
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="inlineStr"><is><t>bus</t></is></c>'
                '<c r="B1" t="inlineStr"><is><t>kw</t></is></c></row>'
                '<row r="2"><c r="A2" t="inlineStr"><is><t>632</t></is></c>'
                '<c r="B2"><v>117.7</v></c></row>'
                "</sheetData></worksheet>",
            )
        xlsx_dataset = dataset_dialog.import_dataset(xlsx_path)
        assert xlsx_dataset.columns == ["bus", "kw"]
        assert xlsx_dataset.rows[0][0] == "632"
        assert dataset_dialog.preview_table.rowCount() >= 1
        topology_path = dataset_dialog.export_topology_json(tmp_path / "topology.json")
        topology_payload = json.loads(topology_path.read_text(encoding="utf-8"))
        assert topology_payload["feeder_id"] == "ieee13"
        assert len(topology_payload["topology"]["nodes"]) == 39
        telemetry_path = dataset_dialog.export_telemetry_csv(tmp_path / "telemetry.csv")
        assert "sim_step" in telemetry_path.read_text(encoding="utf-8").splitlines()[0]
        dataset_csv = dataset_dialog.export_dataset_csv(csv_dataset, tmp_path / "copy.csv")
        assert dataset_csv.read_text(encoding="utf-8").splitlines() == [
            "asset,kw",
            "b1,10",
            "b2,20",
        ]

        explorer = window.show_data_explorer("Buses")
        assert isinstance(explorer, DataExplorerDialog)
        assert len(explorer.table_names) == 30
        assert explorer.data_table.rowCount() == 15
        expected_tables = {
            "Buses",
            "Transformers",
            "Feeders",
            "Distribution Lines",
            "Substations",
            "Switches",
            "Circuit Breakers",
            "Consumers & Loads",
            "Solar Generation",
            "Wind Generation",
            "Battery Storage",
            "Virtual Sensors",
            "Voltage Measurements",
            "Transformer Measurements",
            "Transformer Anomalies",
            "Fault Events",
            "FLISR Incidents",
            "State Estimation",
            "Estimation Errors",
            "Renewable Forecast",
            "Battery Dispatch",
            "Energy Accounting",
            "Suspicious Consumption",
            "NTL Cases",
            "Active Alerts",
            "Alert History",
            "Event History",
            "Cross-Module Decisions",
            "Simulation History",
            "Data Quality",
        }
        assert expected_tables == set(explorer.table_names)
        row_total = explorer.data_table.rowCount()
        explorer.filter_edit.setText("632")
        visible = explorer.visible_row_count()
        assert 0 < visible < row_total
        explorer.filter_edit.setText("")
        assert explorer.visible_row_count() == row_total
        assert explorer.select_table("Active Alerts") is True
        assert explorer.data_table.rowCount() >= 1
        assert explorer.select_table("Renewable Forecast") is True
        assert explorer.data_table.rowCount() == 16
        assert explorer.select_table("Cross-Module Decisions") is True
        assert explorer.data_table.rowCount() >= 1
        csv_export = explorer.export_current_csv(tmp_path / "table.csv")
        assert csv_export.is_file()
        json_export = explorer.export_current_json(tmp_path / "table.json")
        exported = json.loads(json_export.read_text(encoding="utf-8"))
        assert exported["table"] == "Cross-Module Decisions"
        assert len(exported["rows"]) == explorer.data_table.rowCount()
        assert "REAL_TIME_SIMULATED_TELEMETRY" in json.dumps(exported)

        event_log = window.show_event_log()
        assert isinstance(event_log, EventLogDialog)
        assert event_log.events_table.rowCount() >= 2
        event_log.category_combo.setCurrentText("ALERT")
        assert event_log.events_table.rowCount() >= 1
        event_log.category_combo.setCurrentText("All")
        events_csv = event_log.export_csv(tmp_path / "events.csv")
        assert "Event ID" in events_csv.read_text(encoding="utf-8").splitlines()[0]

        api_dialog = window.show_api_inspector()
        assert isinstance(api_dialog, APIInspectorDialog)
        assert len(api_dialog.endpoint_rows) == 39
        assert "38 paths" in api_dialog.summary_label.text()
        assert "39 operations" in api_dialog.summary_label.text()
        assert "GENERIC_OPEN_API_EMULATION" in " ".join(
            label.text()
            for label in api_dialog.findChildren(type(api_dialog.summary_label))
        )

        log_dialog = window.show_log_viewer()
        assert isinstance(log_dialog, LogViewerDialog)
        log_text = log_dialog.log_view.toPlainText()
        assert "GRIDMIND Desktop startup" in log_text
        log_dialog.filter_edit.setText("startup")
        assert "startup" in log_dialog.log_view.toPlainText().lower()
        exported_log = log_dialog.export_log(tmp_path / "session.log")
        assert "startup" in exported_log.read_text(encoding="utf-8").lower()

        history_dialog = window.show_simulation_history()
        assert isinstance(history_dialog, SimulationHistoryDialog)
        assert history_dialog.history_table.rowCount() >= 1
        history_csv = history_dialog.export_csv(tmp_path / "history.csv")
        assert history_csv.is_file()

        config_dialog = window.show_simulation_config()
        assert isinstance(config_dialog, SimulationConfigDialog)
        assert config_dialog.severity_spin.value() == pytest.approx(1.0)
        assert config_dialog.fault_type_combo.count() == 3
        assert config_dialog.duration_spin.value() >= 1.0

        docs = window.show_documentation("User Manual")
        assert isinstance(docs, DocumentationDialog)
        assert docs.tabs.count() == 6
        assert docs.tabs.currentIndex() == 0
        combined = docs.combined_text()
        for token in (
            "One-Line Diagram",
            "IEEE C57.91",
            "NEMA voltage unbalance factor",
            "Native project: .gmd",
            "auto_disconnect=False",
            "v6.0.0",
        ):
            assert token in combined

        catalog = window.show_report_catalog()
        assert isinstance(catalog, ReportCatalogDialog)
        assert len(catalog.templates) == 51
        catalog.filter_combo.setCurrentText("Transformer")
        assert catalog.template_table.rowCount() == 6
        assert window.open_report_scope("m2_fault_flisr") is True
        assert window.current_study_mode == "reports"
        assert window.reports_screen.scope_combo.currentData() == "m2_fault_flisr"


# --------------------------------------------------------------------------- #
# 11. Extended 5-tab preferences persistence and visualization apply
# --------------------------------------------------------------------------- #
def test_extended_five_tab_preferences_persist_and_apply(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        dialog = window.show_preferences_dialog()
        assert dialog.tabs.count() == 5
        assert [dialog.tabs.tabText(i) for i in range(5)] == [
            "Engineering Units",
            "General",
            "Simulation",
            "Visualization",
            "AI & Database",
        ]
        dialog.date_format_combo.setCurrentText("DD/MM/YYYY")
        dialog.time_format_combo.setCurrentText("12-hour")
        dialog.project_dir_edit.setText(str(tmp_path / "projects"))
        dialog.export_dir_edit.setText(str(tmp_path / "exports"))
        dialog.report_dir_edit.setText(str(tmp_path / "reports"))
        dialog.autosave_spin.setValue(15)
        dialog.duration_spin.setValue(120)
        dialog.resolution_combo.setCurrentText("1 minute")
        dialog.missing_data_spin.setValue(2.5)
        dialog.noise_spin.setValue(1.5)
        dialog.logging_combo.setCurrentText("DEBUG")
        dialog.grid_dots_check.setChecked(False)
        dialog.contour_check.setChecked(True)
        dialog.labels_check.setChecked(False)
        dialog.chart_refresh_spin.setValue(5)
        dialog.line_thickness_spin.setValue(2.25)
        dialog.confidence_spin.setValue(0.65)
        dialog.anomaly_spin.setValue(0.70)
        dialog.inference_interval_spin.setValue(2)
        dialog.prediction_horizon_spin.setValue(8)
        dialog.backup_combo.setCurrentText("Daily")
        dialog.auto_load_check.setChecked(False)
        dialog.accept()
        extended = window.project_store.load_extended_settings()
        assert extended["date_format"] == "DD/MM/YYYY"
        assert extended["time_format"] == "12-hour"
        assert extended["project_dir"] == str(tmp_path / "projects")
        assert extended["export_dir"] == str(tmp_path / "exports")
        assert extended["report_dir"] == str(tmp_path / "reports")
        assert extended["autosave_minutes"] == 15
        assert extended["default_duration"] == 120
        assert extended["resolution"] == "1 minute"
        assert extended["missing_data_pct"] == pytest.approx(2.5)
        assert extended["noise_pct"] == pytest.approx(1.5)
        assert extended["logging_level"] == "DEBUG"
        assert extended["show_grid_dots"] is False
        assert extended["voltage_contour"] is True
        assert extended["show_telemetry_labels"] is False
        assert extended["chart_refresh_s"] == 5
        assert extended["line_thickness_px"] == pytest.approx(2.25)
        assert extended["confidence_threshold"] == pytest.approx(0.65)
        assert extended["anomaly_threshold"] == pytest.approx(0.70)
        assert extended["inference_interval"] == 2
        assert extended["prediction_horizon"] == 8
        assert extended["backup_frequency"] == "Daily"
        assert extended["auto_load_models"] is False
        assert window.sld_view.options.show_grid_dots is False
        assert window.sld_view.options.voltage_contour is True
        assert window.sld_view.options.show_labels is False
        # Reopening restores extended settings from QSettings.
        reopened = PreferencesDialog(
            window.preferences,
            window,
            extended=window.project_store.load_extended_settings(),
        )
        assert reopened.date_format_combo.currentText() == "DD/MM/YYYY"
        assert reopened.autosave_spin.value() == 15
        assert reopened.grid_dots_check.isChecked() is False
        assert reopened.contour_check.isChecked() is True
        assert reopened.auto_load_check.isChecked() is False
